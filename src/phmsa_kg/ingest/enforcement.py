"""Enforcement cases and their cited rules (alleged violations) from PHMSA's enforcement export."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

import pandas as pd

from phmsa_kg.facts.models import AllegedViolation, Case, Category
from phmsa_kg.ids import case_iri, category_iri, incident_iri, operator_iri, violation_iri

_CITATION = re.compile(r"^(\d{2,3}\.\d+[a-z]?)((?:\([0-9a-zA-Z]+\))*)$")
_REPORT = re.compile(r"(.+?) - (\d{8})")
_SYSTEM = {"Hazardous Liquid": "hl", "Gas Transmission and Gathering": "gt"}


def split_list(cell: str) -> list[str]:
    return [item.strip() for item in (cell or "").split(",") if item.strip()]


def parse_citation(token: str) -> tuple[str | None, str | None]:
    """`195.452(h)(2)` gives (`195.452`, `(h)(2)`). A US Code citation or a whole part gives (None, None)."""
    match = _CITATION.match(token.strip())
    if not match:
        return None, None
    return match.group(1), match.group(2) or None


def category_votes(df: pd.DataFrame) -> dict[str, Counter]:
    """For each cited section, how often each category appears in cases that have exactly one category."""
    votes: dict[str, Counter] = {}
    for categories, citations in zip(df.Violation_Category, df.Cited_Regulations):
        names = split_list(categories)
        if len(names) != 1:
            continue
        for token in split_list(citations):
            section, _ = parse_citation(token)
            if section:
                votes.setdefault(section, Counter())[names[0]] += 1
    return votes


def infer_category(case_categories: list[str], section: str | None, votes: dict[str, Counter]) -> str | None:
    """PHMSA lists categories once per case; pick the one this citation most likely belongs to."""
    if len(case_categories) == 1:
        return case_categories[0]
    if section is None:
        return None
    best = [(votes.get(section, Counter())[c], c) for c in case_categories]
    best = [b for b in best if b[0] > 0]
    return max(best)[1] if best else None


def read_cases(path: Path, operator_ids: Iterable[int], incident_iris: set[str],
               quarantine: list[str] | None = None) -> tuple[list[Case], list[Category]]:
    """Read the operators' cases. A case with an unreadable opened date is set aside with a reason in `quarantine`."""
    wanted = {int(o) for o in operator_ids}
    df = pd.read_csv(path, sep="\t", dtype=str, keep_default_na=False, encoding="latin-1")
    df = df.apply(lambda column: column.str.strip())
    votes = category_votes(df)

    cases: list[Case] = []
    categories: dict[str, Category] = {}
    for row in df[pd.to_numeric(df.Operator_ID, errors="coerce").isin(wanted)].itertuples(index=False):
        cpf = row.CPF_Number
        try:
            opened = datetime.strptime(row.Opened_Date, "%m/%d/%y").date()
        except ValueError:
            if quarantine is not None:
                quarantine.append(f"case {cpf}: unreadable Opened_Date {row.Opened_Date!r}")
            continue
        names: list[str] = []
        for item in split_list(row.Report_Number):
            match = _REPORT.fullmatch(item)
            if match and match.group(1) in _SYSTEM:
                iri = incident_iri(_SYSTEM[match.group(1)], match.group(2))
                if iri in incident_iris and iri not in names:
                    names.append(iri)
        case_categories = split_list(row.Violation_Category)
        for name in case_categories:
            categories.setdefault(name, Category(iri=category_iri(name), label=name))
        violations: list[AllegedViolation] = []
        for token in dict.fromkeys(split_list(row.Cited_Regulations)):
            section, paragraph = parse_citation(token)
            category = infer_category(case_categories, section, votes)
            violations.append(AllegedViolation(
                iri=violation_iri(cpf, token), case_iri=case_iri(cpf), citation=token, section_number=section,
                paragraph=paragraph, category_iri=category_iri(category) if category else None,
            ))
        cases.append(Case(
            iri=case_iri(cpf), cpf=cpf, operator_iri=operator_iri(int(float(row.Operator_ID))),
            operator_name=row.Operator_Name or None, case_type=row.Case_Type, opened=opened, names=names,
            violations=violations,
        ))
    return cases, list(categories.values())
