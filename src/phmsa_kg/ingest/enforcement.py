"""Enforcement cases and their cited rules (alleged violations) from PHMSA's enforcement export."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import pandas as pd

from phmsa_kg.facts.models import AllegedViolation, Case, Category
from phmsa_kg.ids import case_iri, category_iri, incident_iri, operator_iri, violation_iri

_CITATION = re.compile(r"^(\d{2,3}\.\d+[a-z]?)((?:\([0-9a-zA-Z]+\))*)$")
_REPORT = re.compile(r"(.+?) - (\d{8})")
_SYSTEM = {"Hazardous Liquid": "hl", "Gas Transmission and Gathering": "gt"}
_STATUS: dict[str, Literal["open", "closed"]] = {"OPEN": "open", "CLOSED": "closed"}


def _date(value: str, column: str) -> date | None:
    """A blank date is None. Anything that isn't month/day/two-digit year raises ValueError."""
    if not value:
        return None
    try:
        return datetime.strptime(value, "%m/%d/%y").date()
    except ValueError:
        raise ValueError(f"unreadable {column} {value!r}") from None


def _penalty(value: str, column: str) -> float | None:
    """A blank penalty is None. A `$` and thousands separators are dropped; other text raises ValueError."""
    text = value.replace("$", "").replace(",", "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"unreadable {column} {value!r}") from None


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


def read_cases(path: Path, operator_ids: Iterable[int] | None, incident_iris: set[str],
               quarantine: list[str] | None = None) -> tuple[list[Case], list[Category]]:
    """Read the operators' cases (`None` means every operator). A case with no operator, no opened date, or an
    unreadable date or penalty is set aside with a reason in `quarantine`."""
    df = pd.read_csv(path, sep="\t", dtype=str, keep_default_na=False, encoding="latin-1")
    df = df.apply(lambda column: column.str.strip())
    votes = category_votes(df)
    if operator_ids is not None:
        wanted = {int(o) for o in operator_ids}
        df = df[pd.to_numeric(df.Operator_ID, errors="coerce").isin(wanted)]

    cases: list[Case] = []
    categories: dict[str, Category] = {}
    for row in df.itertuples(index=False):
        cpf = row.CPF_Number
        try:
            if not row.Operator_ID:
                raise ValueError("blank Operator_ID")
            operator_id = int(float(row.Operator_ID))
            opened = _date(row.Opened_Date, "Opened_Date")
            if opened is None:
                raise ValueError("blank Opened_Date")
            closed, final_order = _date(row.Closed_Date, "Closed_Date"), _date(row.Final_Order_Date, "Final_Order_Date")
            proposed = _penalty(row.Proposed_Penalties, "Proposed_Penalties")
            assessed = _penalty(row.Assessed_Penalties, "Assessed_Penalties")
        except ValueError as problem:
            if quarantine is not None:
                quarantine.append(f"case {cpf}: {problem}")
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
            iri=case_iri(cpf), cpf=cpf, operator_iri=operator_iri(operator_id),
            operator_name=row.Operator_Name or None, case_type=row.Case_Type, opened=opened,
            region=row.Region or None, status=_STATUS.get(row.Case_Status.upper()), closed=closed,
            proposed_penalty=proposed, assessed_penalty=assessed, final_order=final_order, names=names,
            violations=violations,
        ))
    return cases, list(categories.values())
