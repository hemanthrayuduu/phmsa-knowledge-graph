"""Hazardous liquid incidents from PHMSA's flagged incident file."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

import pandas as pd

from phmsa_kg.config import INCIDENT_SHEET
from phmsa_kg.facts.models import Cause, Incident, Operator
from phmsa_kg.ids import cause_iri, incident_iri, operator_iri

COLUMNS = [
    "REPORT_NUMBER", "OPERATOR_ID", "NAME", "LOCAL_DATETIME", "ONSHORE_STATE_ABBREVIATION", "SYSTEM_PART_INVOLVED",
    "CAUSE", "CAUSE_DETAILS", "FATAL", "INJURE", "TOTAL_COST_IN84", "UNINTENTIONAL_RELEASE_BBLS",
    "INTENTIONAL_RELEASE_BBLS", "IGNITE_IND", "EXPLODE_IND", "COMMODITY_RELEASED_TYPE", "SIGNIFICANT",
]  # the NARRATIVE column is deliberately never read in this slice


def _text(value) -> str | None:
    return None if value is None or pd.isna(value) or str(value).strip() == "" else str(value).strip()


def _number(value) -> float:
    """Blank means none reported (0). A thousands separator is allowed; other text raises ValueError."""
    text = _text(value)
    return float(text.replace(",", "")) if text is not None else 0.0


def _yes(value) -> bool:
    return (_text(value) or "").upper() == "YES"


def is_hvl(commodity: str | None) -> bool:
    """Highly volatile liquids start with "HVL" (the word also appears inside "NON-HVL")."""
    return (_text(commodity) or "").upper().startswith("HVL")


def total_barrels(unintentional: str | None, intentional: str | None) -> float:
    """PHMSA's significance rule counts intentional plus unintentional barrels."""
    return _number(unintentional) + _number(intentional)


def read_incidents(path: Path, operator_ids: Iterable[int],
                   quarantine: list[str] | None = None) -> tuple[list[Incident], list[Operator], list[Cause]]:
    """Read the operators' incidents. A row missing its date or cause, or with an unreadable number, is set
    aside with a reason in `quarantine` instead of stopping the build."""
    wanted = {int(o) for o in operator_ids}
    df = pd.read_excel(path, sheet_name=INCIDENT_SHEET, dtype=str, usecols=COLUMNS)
    df = df[pd.to_numeric(df.OPERATOR_ID, errors="coerce").isin(wanted)]

    incidents: list[Incident] = []
    causes: dict[str, Cause] = {}
    names: dict[int, tuple[datetime, str | None]] = {}
    for row in df.itertuples(index=False):
        try:
            when_text, category, detail = _text(row.LOCAL_DATETIME), _text(row.CAUSE), _text(row.CAUSE_DETAILS)
            if when_text is None:
                raise ValueError("blank LOCAL_DATETIME")
            if category is None:
                raise ValueError("blank CAUSE")
            when = datetime.strptime(when_text, "%Y-%m-%d %H:%M:%S")
            op = int(float(row.OPERATOR_ID))
            incident = Incident(
                iri=incident_iri("hl", row.REPORT_NUMBER),
                system="hl",
                report_number=row.REPORT_NUMBER,
                operator_iri=operator_iri(op),
                date=when.date(),
                state=_text(row.ONSHORE_STATE_ABBREVIATION),
                line_pipe=(_text(row.SYSTEM_PART_INVOLVED) or "").startswith("ONSHORE PIPELINE"),
                cause_iri=cause_iri(category, detail),
                fatalities=int(_number(row.FATAL)),
                injuries=int(_number(row.INJURE)),
                cost_1984=_number(row.TOTAL_COST_IN84),
                barrels=total_barrels(row.UNINTENTIONAL_RELEASE_BBLS, row.INTENTIONAL_RELEASE_BBLS),
                hvl=is_hvl(row.COMMODITY_RELEASED_TYPE),
                fire=_yes(row.IGNITE_IND),
                explosion=_yes(row.EXPLODE_IND),
                phmsa_significant_flag=_yes(row.SIGNIFICANT),
            )
        except ValueError as problem:
            if quarantine is not None:
                quarantine.append(f"incident hl/{row.REPORT_NUMBER}: {problem}")
            continue
        causes.setdefault(cause_iri(category), Cause(iri=cause_iri(category), label=category))
        if detail:
            causes.setdefault(cause_iri(category, detail),
                              Cause(iri=cause_iri(category, detail), label=detail, broader_iri=cause_iri(category)))
        if op not in names or when >= names[op][0]:
            names[op] = (when, _text(row.NAME))
        incidents.append(incident)
    operators = [Operator(iri=operator_iri(op), operator_id=op, name=name) for op, (_, name) in sorted(names.items())]
    return incidents, operators, list(causes.values())
