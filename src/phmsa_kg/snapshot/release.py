"""Write a staged snapshot's release files, and install a released snapshot into `data/`."""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from datetime import date
from pathlib import Path

from phmsa_kg import config
from phmsa_kg.snapshot.verify import Snapshot, load_snapshot, verify_snapshot

ZIP_TIME = (2026, 11, 1, 0, 0, 0)  # every entry's timestamp, so the same files always give the same zip
STRAY_SUFFIXES = {".part", ".tmp"}  # an unfinished download is no snapshot file
PART_191 = "raw/ecfr_title49_part_191_2026-10-01/"


def release(stage_dir: Path, tag: str, sources: dict[str, dict]) -> Path:
    """Write SHA256SUMS, snapshot.json and `phmsa-kg-<tag>.zip` into `stage_dir`. Returns the zip's path.

    SHA256SUMS lists every snapshot file under `raw/`, sorted: not a hidden file (.DS_Store) or an unfinished
    download (.part). The zip holds exactly the files SHA256SUMS lists, read back from it, in the same order,
    deflated, each dated 2026-11-01 00:00, so the same files always give the same bytes.
    """
    stage_dir = Path(stage_dir)
    names = sorted(path.relative_to(stage_dir).as_posix() for path in (stage_dir / "raw").rglob("*")
                   if path.is_file() and not path.name.startswith(".") and path.suffix not in STRAY_SUFFIXES)
    sums = []
    for name in names:
        with (stage_dir / name).open("rb") as handle:
            sums.append(f"{hashlib.file_digest(handle, 'sha256').hexdigest()}  {name}\n")
    (stage_dir / "SHA256SUMS").write_text("".join(sums))
    (stage_dir / "snapshot.json").write_text(json.dumps({"tag": tag, "sources": sources}, indent=2) + "\n")
    archive = stage_dir / f"phmsa-kg-{tag}.zip"
    listed = [line.split("  ", 1)[1] for line in (stage_dir / "SHA256SUMS").read_text().splitlines()]
    with zipfile.ZipFile(archive, "w") as bundle:
        for name in listed:
            entry = zipfile.ZipInfo(name, date_time=ZIP_TIME)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16  # an ordinary file, readable by everyone
            bundle.writestr(entry, (stage_dir / name).read_bytes())
    return archive


def next_sources(current: Snapshot, stage_dir: Path) -> dict[str, dict]:
    """The staged snapshot's sources: the current snapshot's, with Part 191's folder added to `ecfr`, plus the dated
    wordings (`ecfr-versions`) and the order sample (`final-orders-sample`, as of the day its manifest was written)."""
    sources = {name: source.model_dump(mode="json") for name, source in current.sources.items()}
    if PART_191 not in sources["ecfr"]["paths"]:
        sources["ecfr"]["paths"].append(PART_191)
    sources["ecfr-versions"] = {"as_of": "2026-10-01", "paths": ["raw/ecfr_title49_versions/"]}
    fetched = date.fromtimestamp((Path(stage_dir) / "raw/final_orders_sample/manifest.csv").stat().st_mtime)
    sources["final-orders-sample"] = {"as_of": fetched.isoformat(), "paths": ["raw/final_orders_sample/"]}
    return sources


def install(tag: str, staging: Path = config.STAGING_DIR, data_dir: Path = config.DATA_DIR) -> None:
    """Check `staging/<tag>` against its own SHA256SUMS, copy its `raw/` over `data/raw/`, then its SHA256SUMS and
    snapshot.json into `data/`. Files in `data/raw/` that the snapshot doesn't have are left alone.

    This overwrites the installed snapshot, which stays downloadable from its release.
    """
    stage_dir = Path(staging) / tag
    verify_snapshot(stage_dir, load_snapshot(stage_dir).sources)  # raises SnapshotMismatch naming each problem
    shutil.copytree(stage_dir / "raw", Path(data_dir) / "raw", dirs_exist_ok=True)
    for name in ("SHA256SUMS", "snapshot.json"):  # last, so an interrupted copy fails the next build's check
        shutil.copy2(stage_dir / name, Path(data_dir) / name)
