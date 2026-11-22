"""Pipe manufacturers: the spellings the incident files write, merged to one name each through a lookup table.

The table `data/lookups/manufacturers.csv` starts as a draft and is reviewed at release (for Release 1.0, drafted by
Claude for the spellings the maintainer hadn't reviewed, then checked and corrected by the maintainer): `phmsa-kg
lookups manufacturers --draft` writes the draft from the spellings in the incident files, merging those that differ only in
punctuation, spacing, case or a company suffix, and the known variants of U.S. Steel."""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

from phmsa_kg import config

DRAFT_NOTE = "# draft: reviewed by the maintainer at release (spec 6.4)"
_SUFFIXES = {"INC", "CO", "CORP", "CORPORATION", "COMPANY", "LLC", "LTD"}
_MERGED = {"U S STEEL": "US STEEL", "UNITED STATES STEEL": "US STEEL"}
# What the incident files write where the manufacturer isn't known: the draft table's non-names, in normalized form.
_NO_MANUFACTURER = {
    "UNKNOWN", "UNK", "N A", "NA", "NOT KNOWN", "NOT AVAILABLE", "NOT AVAILABLE AT THIS TIME",
    "NOT KNOWN AT THE TIME OF REPORT", "NOT KNOWN DUE TO AGE", "THIS INFORMATION IS UNKNOWN", "TBD", "T B D",
    "UKNOWN", "UNKNOW", "UNKONWN", "UNKOWN", "UNKWON", "UNK YR UNK", "UNKNOWN AT PRESENT TIME",
    "UNKNOWN YEAR OF MANUFACTURE IS ESTIMATE", "MULTIPLE UNKNOWN EXACTLY WHICH ONE", "UNDETERMINED", "UNSPECIFIED",
}


def normalize_manufacturer(spelling: str) -> str:
    """One name for the spellings that mean the same manufacturer: upper case, punctuation as spaces, spaces
    collapsed, trailing company suffixes dropped, U.S. Steel's variants merged. An empty string means the spelling
    says the manufacturer isn't known."""
    words = re.sub(r"[^A-Z0-9]+", " ", spelling.upper()).split()
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    name = " ".join(words)
    name = _MERGED.get(name, name)
    return "" if name in _NO_MANUFACTURER else name


def draft_lookup(spellings: Iterable[str]) -> list[tuple[str, str]]:
    """(spelling, name) for each distinct spelling, sorted by spelling. The name is `normalize_manufacturer`'s."""
    return [(spelling, normalize_manufacturer(spelling)) for spelling in sorted(set(spellings))]


def write_lookup(path: Path, rows: list[tuple[str, str]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        file.write(DRAFT_NOTE + "\n")
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["spelling", "name"])
        writer.writerows(rows)


def read_lookup(path: Path) -> dict[str, str]:
    """{spelling: name} from the table; lines starting with # are comments. An empty name means no manufacturer."""
    with Path(path).open(newline="", encoding="utf-8") as file:
        lines = (line for line in file if not line.startswith("#"))
        return {row["spelling"]: row["name"] for row in csv.DictReader(lines)}


def incident_spellings(files: Iterable[str] = ("hl", "gt")) -> set[str]:
    """Every distinct PIPE_MANUFACTURER spelling in the incident files, stripped; a blank cell is none."""
    found: set[str] = set()
    for file in files:
        path, sheet = config.INCIDENT_FILES[file]
        column = pd.read_excel(path, sheet_name=sheet, dtype=str, usecols=["PIPE_MANUFACTURER"]).PIPE_MANUFACTURER
        found |= {text for text in column.dropna().str.strip() if text}
    return found
