"""Local text embeddings. The model runs on ONNX through fastembed (no torch) and lives in `cache_dir() / "models"`.

`fetch_model` is the one function that downloads anything. Every other path loads the model from disk only, and a
build without the model writes its chunks and skips the vectors."""

from __future__ import annotations

import hashlib
import math
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import numpy as np

from phmsa_kg import config

MODEL_ID = "BAAI/bge-small-en-v1.5"
DIM = 384
BATCH = 64
SAVE_EVERY = 1024  # texts embedded between saves of the cache, so an interrupted run keeps its work


class Embedder(Protocol):
    model_id: str
    revision: str
    dim: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


def model_dir() -> Path:
    return config.cache_dir() / "models"


def _hf_folder(model: str = MODEL_ID) -> str:
    from fastembed import TextEmbedding

    (info,) = [m for m in TextEmbedding.list_supported_models() if m["model"] == model]
    return "models--" + info["sources"]["hf"].replace("/", "--")


def model_revision(directory: Path | None = None) -> str | None:
    """The Hugging Face commit of the model on disk, or None when the model isn't there."""
    refs = (directory or model_dir()) / _hf_folder() / "refs" / "main"
    snapshots = (directory or model_dir()) / _hf_folder() / "snapshots"
    if refs.exists() and (snapshots / refs.read_text().strip()).is_dir():
        return refs.read_text().strip()
    found = sorted(snapshots.iterdir()) if snapshots.is_dir() else []
    return found[0].name if len(found) == 1 else None


class LocalEmbedder:
    """The model of Decision 1, loaded from the model folder only: it never reaches the network."""

    model_id = MODEL_ID
    dim = DIM

    def __init__(self, directory: Path | None = None):
        from fastembed import TextEmbedding

        directory = directory or model_dir()
        revision = model_revision(directory)
        if revision is None:
            raise FileNotFoundError(f"no model at {directory}")
        self.revision = revision
        self._model = TextEmbedding(MODEL_ID, cache_dir=str(directory), local_files_only=True,
                                  threads=os.cpu_count())

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._model.embed(list(texts), batch_size=BATCH)]


class StubEmbedder:
    """Deterministic unit vectors from a hash of the text, for tests."""

    model_id = "stub-embedder"
    revision = "stub-1"

    def __init__(self, dim: int = 32):
        self.dim = dim

    def _vector(self, text: str) -> list[float]:
        seed = hashlib.sha256(text.encode()).digest()
        raw = [hashlib.sha256(seed + i.to_bytes(4, "big")).digest()[0] - 127.5 for i in range(self.dim)]
        norm = math.sqrt(sum(x * x for x in raw))
        return [x / norm for x in raw]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]


def local_embedder() -> tuple[Embedder | None, str]:
    """The local model, or None with the line a build prints when it can't be used."""
    directory = model_dir()
    skipped = f"Embeddings skipped: no model at {directory}"
    try:
        return LocalEmbedder(directory), ""
    except ImportError:
        return None, f"{skipped} (the embed extra isn't installed)"
    except FileNotFoundError:
        return None, skipped
    except (ValueError, RuntimeError, OSError) as failure:
        return None, f"{skipped} (the model failed to load: {type(failure).__name__})"


def fetch_model() -> Path:
    """Download the model into the model folder (the only download in the project) and check it loads from there."""
    from fastembed import TextEmbedding

    directory = model_dir()
    directory.mkdir(parents=True, exist_ok=True)
    TextEmbedding(MODEL_ID, cache_dir=str(directory))
    LocalEmbedder(directory)
    return directory


def cache_file(embedder: Embedder) -> Path:
    return config.cache_dir() / "embeddings" / (embedder.model_id.replace("/", "--") + ".npz")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _load_cache(path: Path, dim: int) -> dict[str, np.ndarray]:
    if not path.exists():
        return {}
    with np.load(path) as stored:
        if stored["vectors"].shape[1:] != (dim,):
            return {}
        return dict(zip(stored["hashes"].tolist(), stored["vectors"], strict=True))


def _save_cache(path: Path, vectors: dict[str, np.ndarray], dim: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = sorted(vectors)
    matrix = np.array([vectors[k] for k in keys], dtype=np.float32).reshape(len(keys), dim)
    temporary = path.with_name(path.name + ".tmp.npz")
    np.savez(temporary, hashes=np.array(keys), vectors=matrix)
    temporary.replace(path)


def embed_all(embedder: Embedder, texts: Sequence[str], cache: Path | None = None) -> np.ndarray:
    """One float32 row per text, in order. Each distinct text is embedded once, and remembered in the cache by the
    SHA-256 of the text (the cache never holds the text itself)."""
    cache = cache or cache_file(embedder)
    known = _load_cache(cache, embedder.dim)
    hashes = [_hash(t) for t in texts]
    todo = list(dict.fromkeys((h, t) for h, t in zip(hashes, texts, strict=True) if h not in known))
    todo.sort(key=lambda pair: len(pair[1]))  # similar lengths batch together, so little padding; rows are keyed by hash
    for start in range(0, len(todo), SAVE_EVERY):
        batch = todo[start:start + SAVE_EVERY]
        for (h, _), vector in zip(batch, embedder.embed([t for _, t in batch]), strict=True):
            known[h] = np.asarray(vector, dtype=np.float32)
        _save_cache(cache, known, embedder.dim)
    if not texts:
        return np.zeros((0, embedder.dim), dtype=np.float32)
    return np.array([known[h] for h in hashes], dtype=np.float32)
