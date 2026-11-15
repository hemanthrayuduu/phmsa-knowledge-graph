import numpy as np
import pytest

from phmsa_kg import config, embed
from phmsa_kg.embed import MODEL_ID, LocalEmbedder, StubEmbedder, embed_all, local_embedder, model_dir

REAL_MODELS = config.cache_dir() / "models"  # read at import: the tests' autouse fixture moves the cache afterwards


def test_stub_vectors_are_deterministic_unit_vectors():
    stub = StubEmbedder(dim=16)
    a, b, again = stub.embed(["one", "two", "one"])
    assert a == again and a != b and len(a) == stub.dim == 16
    assert sum(x * x for x in a) == pytest.approx(1.0)


def test_embeddings_are_cached_by_the_hash_of_the_text(tmp_path):
    calls: list[list[str]] = []

    class Counting(StubEmbedder):
        def embed(self, texts):
            calls.append(list(texts))
            return super().embed(texts)

    cache = tmp_path / "cache.npz"
    first = embed_all(Counting(dim=8), ["a", "b", "a"], cache)
    assert first.shape == (3, 8) and calls == [["a", "b"]]  # the repeat is embedded once
    second = embed_all(Counting(dim=8), ["b", "c"], cache)
    assert calls[-1] == ["c"] and np.allclose(second[0], first[1])
    assert cache.exists()
    assert embed_all(Counting(dim=8), [], cache).shape == (0, 8)


def test_the_cache_holds_no_text(tmp_path):
    cache = tmp_path / "cache.npz"
    embed_all(StubEmbedder(dim=8), ["a distinctive made-up sentence"], cache)
    assert b"distinctive" not in cache.read_bytes()


def test_a_missing_model_gives_no_embedder(tmp_path, monkeypatch):
    monkeypatch.setenv("PHMSA_KG_CACHE_DIR", str(tmp_path))
    embedder, message = local_embedder()
    assert embedder is None and message == f"Embeddings skipped: no model at {tmp_path / 'models'}"
    assert model_dir() == tmp_path / "models"


@pytest.mark.data
def test_the_local_model_puts_a_paraphrase_first(monkeypatch):
    monkeypatch.setattr(embed, "model_dir", lambda: REAL_MODELS)
    embedder, message = local_embedder()
    if embedder is None:
        pytest.skip(message)
    assert isinstance(embedder, LocalEmbedder) and embedder.model_id == MODEL_ID and embedder.dim == 384
    texts = ["The operator shut down the pump after a seal leaked crude oil.",
             "A transformer fire interrupted the supply of electricity to the town.",
             "Pipeline welds corroded and the line was taken out of service."]
    docs = np.array(embedder.embed(texts))
    query = np.array(embedder.embed(["A seal on the pump leaked oil, so the operator stopped it."]))[0]
    assert int(np.argmax(docs @ query)) == 0
    assert embedder.revision == embed.model_revision(REAL_MODELS)


def test_texts_are_embedded_longest_last_and_come_back_in_input_order(tmp_path):
    seen: list[list[str]] = []

    class Recording(StubEmbedder):
        def embed(self, texts):
            seen.append(list(texts))
            return super().embed(texts)

    texts = ["a longer made-up text here", "short", "a medium text", "short"]
    result = embed_all(Recording(dim=8), texts, tmp_path / "c.npz")
    assert [len(t) for t in seen[0]] == sorted(len(t) for t in seen[0])
    assert np.allclose(result, np.array(StubEmbedder(dim=8).embed(texts)), atol=1e-6)


def test_a_model_that_fails_to_load_names_the_exception(tmp_path, monkeypatch):
    class Broken:
        def __init__(self, directory):
            raise RuntimeError("corrupt")

    monkeypatch.setattr(embed, "LocalEmbedder", Broken)
    embedder, message = local_embedder()
    assert embedder is None and "RuntimeError" in message and "corrupt" not in message
