"""Dated wordings of each section, and which one was in force when a case opened."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path

from phmsa_kg import config
from phmsa_kg.facts.models import SectionVersion
from phmsa_kg.ids import version_iri

BASELINE = date(2016, 12, 19)  # the date of every part's oldest version: a section first dated later is newer than that
EFFECT_LAG = timedelta(days=365)  # amendment notes give publication dates, and a rule can take effect up to a year later
_MONTHS = {name: number for number, name in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
_DATE = re.compile(r"\b(Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),\s+(\d{4})")


def amendment_dates(cita: str) -> list[date]:
    """Every `Month D, YYYY` date in an amendment note (`CITA` or `SOURCE`), oldest first."""
    found = {date(int(year), _MONTHS[month[:3].lower()], int(day)) for month, day, year in _DATE.findall(cita)}
    return sorted(found)


def read_versions(part: str, raw_dir: Path = config.RAW_DIR) -> list[SectionVersion]:
    """One version for each section and date the eCFR lists for a part, with the wording from that date's file.

    The substantive entry of a repeated date wins. `text` is None when the date's file lacks the section.
    `text` starts with the section's heading, since the title changes too. `raw_dir` is the snapshot's raw folder.
    """
    from phmsa_kg.cfr.parse import section_texts  # parse reads amendment dates from here

    def under(path: Path) -> Path:
        return Path(raw_dir) / path.relative_to(config.RAW_DIR)

    entries = [e for e in json.loads(under(config.part_versions_file(part)).read_text())["content_versions"]
               if e["type"] == "section"]
    chosen: dict[tuple[str, str], dict] = {}
    for entry in entries:
        key = (entry["identifier"], entry["date"])
        if key not in chosen or (entry["substantive"] and not chosen[key]["substantive"]):
            chosen[key] = entry
    texts: dict[str, dict[str, str]] = {}
    versions: list[SectionVersion] = []
    for section in sorted({identifier for identifier, _ in chosen}, key=lambda n: [int(x) if x.isdigit() else x
                                                                                  for x in re.split(r"(\d+)", n)]):
        days = sorted(day for identifier, day in chosen if identifier == section)
        for day, until in zip(days, [*days[1:], None]):
            if day not in texts:
                path = under(config.ECFR_VERSIONS_DIR) / f"part-{part}" / f"{day}.xml"
                texts[day] = section_texts(path) if path.is_file() else {}
            entry = chosen[(section, day)]
            versions.append(SectionVersion(
                iri=version_iri(section, date.fromisoformat(day)), section_number=section,
                in_force_from=date.fromisoformat(day), in_force_until=date.fromisoformat(until) if until else None,
                substantive=entry["substantive"], removed=entry["removed"], text=texts[day].get(section)))
    return versions


def version_in_force(opened: date, versions: Sequence[SectionVersion], amended: Sequence[date] | None) -> str | None:
    """The IRI of the version in force on `opened`, or None when the wording may differ from every version held.

    A case that predates the eCFR's history still gets the oldest version when its section was not amended since, nor
    in the year before the case opened (a rule published then may not have taken effect yet). `amended` None means the
    amendment record is unknown or partial (no current text, or a note that points to the List of CFR Sections
    Affected), which counts as amended.
    """
    for v in versions:
        if v.in_force_from <= opened and (v.in_force_until is None or opened < v.in_force_until):
            return None if v.removed else v.iri
    if (versions and amended is not None and not versions[0].removed
            and opened < versions[0].in_force_from <= BASELINE
            and not any(opened - EFFECT_LAG < day <= versions[0].in_force_from for day in amended)):
        return versions[0].iri
    return None
