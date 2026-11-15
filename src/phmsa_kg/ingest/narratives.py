"""Incident narratives, read only from a snapshot whose names, e-mail addresses and phone numbers are scrubbed."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

from phmsa_kg import config
from phmsa_kg.ids import incident_iri
from phmsa_kg.ingest.incidents import _text

FIRST_SCRUBBED = (2026, 11)  # `data-2026-11` is the first snapshot with its narratives scrubbed


class UnscrubbedSnapshot(Exception):
    """The snapshot is older than the first scrubbed one, so its narratives may hold names and contact details."""

    def __init__(self, tag: str):
        super().__init__(f"The snapshot {tag!r} is older than data-{FIRST_SCRUBBED[0]}-{FIRST_SCRUBBED[1]:02d}, "
                         "the first with scrubbed narratives, so they aren't read.")
        self.tag = tag


def _scrubbed(tag: str) -> bool:
    match = re.fullmatch(r"(?:.*-)?(\d{4})-(\d{2})", tag)
    return match is not None and (int(match.group(1)), int(match.group(2))) >= FIRST_SCRUBBED


def read_narratives(raw_dir: Path, operators: Iterable[int] | None = None) -> dict[str, str]:
    """Incident IRI to narrative text, for the operators (`None` means every operator); blank narratives are skipped.
    `raw_dir`'s parent holds `snapshot.json`. Raises `UnscrubbedSnapshot` when its tag is earlier than data-2026-11."""
    raw_dir = Path(raw_dir)
    tag = json.loads((raw_dir.parent / "snapshot.json").read_text())["tag"]
    if not _scrubbed(tag):
        raise UnscrubbedSnapshot(tag)
    wanted = None if operators is None else {int(o) for o in operators}
    found: dict[str, str] = {}
    for file, (path, sheet) in config.INCIDENT_FILES.items():
        df = pd.read_excel(raw_dir / path.relative_to(config.RAW_DIR), sheet_name=sheet, dtype=str,
                           usecols=["REPORT_NUMBER", "OPERATOR_ID", "NARRATIVE"])
        if wanted is not None:
            df = df[pd.to_numeric(df.OPERATOR_ID, errors="coerce").isin(wanted)]
        for row in df.itertuples(index=False):
            text = _text(row.NARRATIVE)
            if text is not None:
                found[incident_iri(file, row.REPORT_NUMBER)] = text
    return found
