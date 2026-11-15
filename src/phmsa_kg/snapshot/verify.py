"""Check the data snapshot against SHA256SUMS before anything reads it, and name the code that read it."""

from __future__ import annotations

import hashlib
import re
import subprocess
from collections.abc import Iterable
from datetime import date
from pathlib import Path

from pydantic import BaseModel

from phmsa_kg import config

_CHECKSUM_LINE = re.compile(r"([0-9a-f]{64})  (.+)")  # as `shasum -a 256` writes it: the hash, two spaces, the path


class Source(BaseModel):
    """One source of the snapshot: when its data is as of, and its files (a path ending in `/` is a folder)."""

    as_of: date
    paths: list[str]


class Snapshot(BaseModel):
    tag: str
    sources: dict[str, Source]


class SnapshotMismatch(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("The snapshot doesn't match SHA256SUMS:\n" + "\n".join(f"  {problem}" for problem in problems))
        self.problems = problems


def load_snapshot(data_dir: Path = config.DATA_DIR) -> Snapshot:
    return Snapshot.model_validate_json((Path(data_dir) / "snapshot.json").read_text())


def _checksums(data_dir: Path) -> list[tuple[str, str]]:
    """The `(path, sha256)` entries of SHA256SUMS, in file order."""
    entries = []
    for number, line in enumerate((data_dir / "SHA256SUMS").read_text().splitlines(), start=1):
        if line.strip():
            entry = _CHECKSUM_LINE.fullmatch(line)
            if entry is None:  # never skip a line: a file left out of the check would go unnoticed
                raise SnapshotMismatch([f"SHA256SUMS line {number}: not a checksum entry"])
            digest, path = entry.groups()
            entries.append((path, digest))
    return entries


def _inside(path: str, listed: str) -> bool:
    """Whether `path` is the file `listed`, or lies inside the folder `listed`."""
    return path == listed or (listed.endswith("/") and path.startswith(listed))


def source_of(path: Path, snapshot: Snapshot, data_dir: Path = config.DATA_DIR) -> str | None:
    """The name of the snapshot source that lists `path` (a file or a folder lying inside one of its paths), or None
    when no source does, so that nothing checks it."""
    relative = Path(path).relative_to(data_dir).as_posix()
    return next((name for name, source in snapshot.sources.items()
                 if any(_inside(relative, listed) or _inside(relative + "/", listed) for listed in source.paths)), None)


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def verify_snapshot(data_dir: Path, sources: Iterable[str]) -> Snapshot:
    """Check every SHA256SUMS entry under the sources' paths, and that each source has at least one.

    Raises SnapshotMismatch naming each problem: first the files, in SHA256SUMS order, then the sources, in the
    order given. Files that SHA256SUMS doesn't list are not looked at.
    """
    data_dir = Path(data_dir)
    snapshot = load_snapshot(data_dir)
    names = list(sources)
    paths = {name: snapshot.sources[name].paths for name in names if name in snapshot.sources}
    problems: list[str] = []
    with_files: set[str] = set()
    for path, digest in _checksums(data_dir):
        owners = [name for name, listed in paths.items() if any(_inside(path, p) for p in listed)]
        with_files.update(owners)
        if owners:
            file = data_dir / path
            if not file.is_file():
                problems.append(f"{path}: missing")
            elif _sha256(file) != digest:
                problems.append(f"{path}: checksum differs")
    for name in names:
        if name not in snapshot.sources:
            problems.append(f"{name}: not in snapshot.json")
        elif name not in with_files:
            problems.append(f"{name}: no files listed")
    if problems:
        raise SnapshotMismatch(problems)
    return snapshot


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=config.ROOT, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def code_commit() -> str:
    """The commit the code is at, with `-dirty` added when tracked files have changes. `unknown` outside git."""
    try:
        commit = _git("rev-parse", "HEAD")
        changed = _git("status", "--porcelain", "--untracked-files=no")
    except (OSError, subprocess.CalledProcessError):  # git isn't installed, or there is no repository or commit
        return "unknown"
    return commit + "-dirty" if changed else commit
