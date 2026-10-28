"""Stage the current snapshot: the folder where the next one is built."""

from __future__ import annotations

import shutil
from pathlib import Path

from phmsa_kg import config
from phmsa_kg.snapshot.verify import _checksums, load_snapshot, verify_snapshot


def stage(tag: str, data_dir: Path = config.DATA_DIR, staging: Path = config.STAGING_DIR) -> Path:
    """Check every file SHA256SUMS lists, then copy each to `staging/<tag>/raw/…`. Returns `staging/<tag>`.

    Refuses when `staging/<tag>` exists: staging again would copy the originals over files a later step has
    changed, such as narratives with their names removed. Files in `data/raw` that SHA256SUMS doesn't list are
    left behind.
    """
    target = Path(staging) / tag
    if target.exists():
        raise FileExistsError(f"{target} already exists: delete that folder to stage {tag} again")
    data_dir = Path(data_dir)
    verify_snapshot(data_dir, load_snapshot(data_dir).sources)
    for path, _ in _checksums(data_dir):
        (target / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(data_dir / path, target / path)
    return target
