"""Delete the builds in `data/build` that nothing keeps: each full build writes about 290 MB, and the disk filled once."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

BUILD_ID = re.compile(r"(?:all|slice)-\d{8}T\d{6}Zx*$")


def _pinned(build_dir: Path, gold: Path) -> set[str]:
    """The build IDs listed in `keep.txt` (one a line, `#` starts a comment; a path to the folder works too) and named
    anywhere in the question set. A `keep.txt` line that names no build raises ValueError, so nothing is deleted."""
    pinned: set[str] = set()
    keep = build_dir / "keep.txt"
    if keep.exists():
        for number, line in enumerate(keep.read_text().splitlines(), 1):
            entry = line.split("#")[0].strip()
            if not entry:
                continue
            if not BUILD_ID.match(Path(entry).name):
                raise ValueError(f"{keep} line {number} names no build: {entry!r}. Nothing was deleted.")
            pinned.add(Path(entry).name)
    if Path(gold).exists():
        pinned |= {found.group(0) for found in re.finditer(r"(?:all|slice)-\d{8}T\d{6}Zx*", Path(gold).read_text())}
    return pinned


def _size(path: Path) -> int:
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file())


def prune(build_dir: Path, gold: Path) -> dict[str, int]:
    """Delete every build folder except the one `latest.txt` names and those `keep.txt` or `gold` name, failed builds
    (no `build.json`) first and among the rest. Returns the bytes freed, by build ID. Only folders named like a build
    ID are touched. Raises FileNotFoundError, deleting nothing, when `latest.txt` is missing or names no folder."""
    build_dir = Path(build_dir)
    latest = build_dir / "latest.txt"
    if not latest.exists() or not (build_dir / latest.read_text().strip()).is_dir():
        raise FileNotFoundError(f"{latest} doesn't name a build in {build_dir}")
    keep = _pinned(build_dir, gold) | {latest.read_text().strip()}
    freed: dict[str, int] = {}
    builds = sorted((p for p in build_dir.iterdir() if p.is_dir() and BUILD_ID.match(p.name)),
                    key=lambda p: ((p / "build.json").exists(), p.name))  # the failed ones first
    for path in builds:
        if path.name not in keep:
            freed[path.name] = _size(path)
            shutil.rmtree(path)
    return freed
