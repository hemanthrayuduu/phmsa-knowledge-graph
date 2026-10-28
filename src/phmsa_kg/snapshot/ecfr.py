"""Fetch 49 CFR Part 191, and every dated wording of Parts 191, 192 and 195, from the eCFR versioner API."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from phmsa_kg.snapshot.http import http_get

ECFR_API = "https://www.ecfr.gov/api/versioner/v1"
FIRST_ISSUE = "2017-01-01"  # the eCFR has nothing dated earlier


def section_dates(versions: dict) -> list[str]:
    """The dates a section of the part took a new wording, oldest first. Appendices aren't modeled."""
    return sorted({entry["date"] for entry in versions["content_versions"] if entry["type"] == "section"})


def _save(get: Callable[[str], bytes], url: str, path: Path) -> None:
    """Download `url` to `path`, unless a non-empty file is already there: a rerun resumes."""
    if path.is_file() and path.stat().st_size > 0:
        return
    body = get(url)  # before the folder is made, so a failed fetch leaves nothing behind
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def fetch_ecfr(raw: Path, edition: str = "2026-10-01", get: Callable[[str], bytes] = http_get) -> dict[str, int]:
    """Download Part 191 as of `edition`, then each dated wording of Parts 191, 192 and 195 into `raw`.

    The dates come from the version lists: the one fetched here for Part 191, and the snapshot's own for 192 and 195.
    A wording dated before FIRST_ISSUE (each part's oldest, 2016-12-19) is fetched as of FIRST_ISSUE and saved under its
    own date: no version of these parts is dated in between, so it is the same wording. Returns the number of dates
    per part.
    """
    raw = Path(raw)
    part_191 = raw / f"ecfr_title49_part_191_{edition}"
    _save(get, f"{ECFR_API}/full/{edition}/title-49.xml?part=191", part_191 / "part-191.xml")
    _save(get, f"{ECFR_API}/versions/title-49.json?part=191&issue_date%5Blte%5D={edition}",
          part_191 / "versions-191.json")
    current = raw / f"ecfr_title49_parts_192_195_{edition}"
    version_lists = {"191": part_191 / "versions-191.json", "192": current / "versions-192.json",
                     "195": current / "versions-195.json"}
    dates_per_part: dict[str, int] = {}
    for part, version_list in version_lists.items():
        dates = section_dates(json.loads(version_list.read_text()))
        for date in dates:
            as_of = max(date, FIRST_ISSUE)  # dates are ISO text, so this is the later of the two
            _save(get, f"{ECFR_API}/full/{as_of}/title-49.xml?part={part}",
                  raw / "ecfr_title49_versions" / f"part-{part}" / f"{date}.xml")
        dates_per_part[part] = len(dates)
    return dates_per_part
