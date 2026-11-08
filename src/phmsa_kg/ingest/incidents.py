"""Hazardous liquid and gas incidents from PHMSA's flagged incident files."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Literal

import pandas as pd

from phmsa_kg import config
from phmsa_kg.facts.models import Cause, Incident, Operator
from phmsa_kg.ids import cause_iri, incident_iri, operator_iri
from phmsa_kg.ingest.operators import Observation

COLUMNS = [
    "REPORT_NUMBER", "OPERATOR_ID", "NAME", "LOCAL_DATETIME", "ONSHORE_STATE_ABBREVIATION", "SYSTEM_PART_INVOLVED",
    "CAUSE", "CAUSE_DETAILS", "FATAL", "INJURE", "TOTAL_COST_IN84", "IGNITE_IND", "EXPLODE_IND",
    "COMMODITY_RELEASED_TYPE", "SIGNIFICANT", "ON_OFF_SHORE", "INSTALLATION_YEAR", "MATERIAL_INVOLVED",
    "PIPE_MANUFACTURER",
]  # in both files; the NARRATIVE column is deliberately never read
LIQUID_COLUMNS = ["UNINTENTIONAL_RELEASE_BBLS", "INTENTIONAL_RELEASE_BBLS"]  # the gas file has no barrels
GAS_COLUMNS = ["SYSTEM_TYPE", "PIPELINE_FUNCTION"]
CONTACT_COLUMNS = [
    "PREPARER_EMAIL", "PREPARER_FAX", "PREPARER_NAME", "PREPARER_TELEPHONE", "PREPARER_TITLE", "LOCAL_CONTACT_EMAIL",
    "LOCAL_CONTACT_NAME", "LOCAL_CONTACT_TELEPHONE", "AUTHORIZER_EMAIL", "AUTHORIZER_NAME", "AUTHORIZER_TELEPHONE",
    "AUTHORIZER_TITLE",
]  # people's details: never copied into the facts, and a value in any of them stops the build
_GAS_SYSTEMS: tuple[tuple[str, Literal["gt", "gg", "ungs"]], ...] = (("GT", "gt"), ("GG", "gg"), ("UNGS", "ungs"))
_GATHERING_TYPES: dict[str, Literal["a", "b", "c", "offshore"]] = {  # PIPELINE_FUNCTION values
    "TYPE A GATHERING": "a", "TYPE B GATHERING": "b", "TYPE C GATHERING": "c", "OFFSHORE GATHERING": "offshore"}


class ContactDetailsPresent(Exception):
    """A contact column holds a value, so the build stops until that data is dealt with."""

    def __init__(self, columns: list[str]):
        super().__init__(f"contact details found in {', '.join(columns)}")
        self.columns = columns


def incident_columns(file: Literal["hl", "gt"]) -> list[str]:
    """The columns the reader uses from a file, the contact columns aside."""
    return COLUMNS + (LIQUID_COLUMNS if file == "hl" else GAS_COLUMNS)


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


def _gas_system(value: str | None) -> Literal["gt", "gg", "ungs"]:
    """`GT (Gas Transmission)` gives gt, `GG (Gas Gathering)` gg and `UNGS (Underground ...)` ungs."""
    text = (_text(value) or "").upper()
    for prefix, system in _GAS_SYSTEMS:
        if text.startswith(prefix):
            return system
    raise ValueError(f"unknown SYSTEM_TYPE {value!r}")


def _installation_year(value: str | None) -> int | None:
    text = _text(value)
    return int(text) if text is not None and re.fullmatch(r"\d{4}", text) else None


def read_incidents(path: Path, file: Literal["hl", "gt"], operator_ids: Iterable[int] | None = None,
                   quarantine: list[str] | None = None,
                   names: list[Observation] | None = None) -> tuple[list[Incident], list[Operator], list[Cause]]:
    """Read a file's incidents for the operators (`None` means every operator). A row missing its date or cause,
    or with an unreadable number, is set aside with a reason in `quarantine` instead of stopping the build.
    Raises `ContactDetailsPresent`, before any row is read, when a contact column holds a value.

    `names` collects the operator name each incident read gives, as (operator ID, the incident's date, NAME or None).
    The operators returned are named by each one's latest incident in this file alone."""
    df = pd.read_excel(path, sheet_name=config.INCIDENT_FILES[file][1], dtype=str,
                       usecols=incident_columns(file) + CONTACT_COLUMNS)
    filled = [column for column in CONTACT_COLUMNS if df[column].map(_text).notna().any()]
    if filled:
        raise ContactDetailsPresent(filled)
    if operator_ids is not None:
        wanted = {int(o) for o in operator_ids}
        df = df[pd.to_numeric(df.OPERATOR_ID, errors="coerce").isin(wanted)]

    incidents: list[Incident] = []
    causes: dict[str, Cause] = {}
    latest: dict[int, tuple[datetime, str | None]] = {}
    for row in df.itertuples(index=False):
        try:
            when_text, category, detail = _text(row.LOCAL_DATETIME), _text(row.CAUSE), _text(row.CAUSE_DETAILS)
            if when_text is None:
                raise ValueError("blank LOCAL_DATETIME")
            if category is None:
                raise ValueError("blank CAUSE")
            if _text(row.OPERATOR_ID) is None:
                raise ValueError("blank OPERATOR_ID")
            when = datetime.strptime(when_text, "%Y-%m-%d %H:%M:%S")
            op = int(float(row.OPERATOR_ID))
            liquid = file == "hl"
            incident = Incident(
                iri=incident_iri(file, row.REPORT_NUMBER),
                file=file,
                system="hl" if liquid else _gas_system(row.SYSTEM_TYPE),
                report_number=row.REPORT_NUMBER,
                operator_iri=operator_iri(op),
                date=when.date(),
                state=_text(row.ONSHORE_STATE_ABBREVIATION),
                line_pipe=(_text(row.SYSTEM_PART_INVOLVED) or "").startswith("ONSHORE PIPELINE"),
                cause_iri=cause_iri(category, detail),
                fatalities=int(_number(row.FATAL)),
                injuries=int(_number(row.INJURE)),
                cost_1984=_number(row.TOTAL_COST_IN84),
                barrels=total_barrels(row.UNINTENTIONAL_RELEASE_BBLS, row.INTENTIONAL_RELEASE_BBLS) if liquid else None,
                hvl=is_hvl(row.COMMODITY_RELEASED_TYPE),
                fire=_yes(row.IGNITE_IND),
                explosion=_yes(row.EXPLODE_IND),
                phmsa_significant_flag=_yes(row.SIGNIFICANT),
                gathering_type=None if liquid else _GATHERING_TYPES.get((_text(row.PIPELINE_FUNCTION) or "").upper()),
                offshore=(_text(row.ON_OFF_SHORE) or "").upper() == "OFFSHORE",
                material=_text(row.MATERIAL_INVOLVED),
                installation_year=_installation_year(row.INSTALLATION_YEAR),
                manufacturer_as_written=_text(row.PIPE_MANUFACTURER),
            )
        except ValueError as problem:
            if quarantine is not None:
                quarantine.append(f"incident {file}/{row.REPORT_NUMBER}: {problem}")
            continue
        causes.setdefault(cause_iri(category), Cause(iri=cause_iri(category), label=category))
        if detail:
            causes.setdefault(cause_iri(category, detail),
                              Cause(iri=cause_iri(category, detail), label=detail, broader_iri=cause_iri(category)))
        name = _text(row.NAME)
        if op not in latest or when >= latest[op][0]:
            latest[op] = (when, name)
        if names is not None:
            names.append((op, when.date(), name))
        incidents.append(incident)
    operators = [Operator(iri=operator_iri(op), operator_id=op, name=name) for op, (_, name) in sorted(latest.items())]
    return incidents, operators, list(causes.values())
