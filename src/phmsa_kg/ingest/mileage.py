"""Miles of hazardous liquid pipe by operator, year and state (annual reports, Part I: decade by state)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import openpyxl

from phmsa_kg.facts.models import MileageRecord
from phmsa_kg.ids import mileage_iri, operator_iri

STATES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA", "COLORADO": "CO",
    "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC", "FLORIDA": "FL", "GEORGIA": "GA",
    "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS",
    "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA",
    "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT",
    "NEBRASKA": "NE", "NEVADA": "NV", "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM",
    "NEW YORK": "NY", "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK",
    "OREGON": "OR", "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD",
    "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA",
    "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY", "PUERTO RICO": "PR", "GUAM": "GU",
    "VIRGIN ISLANDS": "VI", "AMERICAN SAMOA": "AS", "NORTHERN MARIANA ISLANDS": "MP", "WASHINGTON DC": "DC",
}
SHEET = "HL AR Part I"
COLUMNS = ("REPORT_YEAR", "OPERATOR_ID", "STATE_NAME", "PARTITOTAL")


def state_code(name: str | None) -> str | None:
    text = str(name or "").strip().upper()
    if text.startswith("OCS-"):
        return "OCS"  # federal offshore waters (Outer Continental Shelf)
    return STATES.get(text)


def _int(value) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _float(value) -> float:
    """Blank means no miles (0). A thousands separator is allowed; other text raises ValueError."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return 0.0
    return float(str(value).replace(",", ""))


def read_decade_mileage(annual_dir: Path, operator_ids: Iterable[int], years: range = range(2010, 2026),
                        quarantine: list[str] | None = None) -> list[MileageRecord]:
    """Sum each operator's reported miles per year and state (PHMSA files one report per commodity and per
    interstate/intrastate pipe, so one operator can have several rows for the same state). A row with an
    unreadable mileage is set aside with a reason in `quarantine`, never counted as zero."""
    wanted = {int(o) for o in operator_ids}
    totals: dict[tuple[int, int, str], float] = {}
    for year in years:
        workbook = openpyxl.load_workbook(Path(annual_dir) / f"annual_hazardous_liquid_{year}.xlsx", read_only=True)
        try:
            rows = workbook[SHEET].iter_rows(values_only=True)
            header = next(([str(v) if v is not None else "" for v in row] for row in rows
                           if row and sum(v not in (None, "") for v in row) > 3), None)
            if header is None:
                continue
            ix = {c: header.index(c) for c in COLUMNS}
            for row in rows:
                if not row or row[0] in (None, ""):
                    continue
                row = tuple(row) + (None,) * (len(header) - len(row))
                operator = _int(row[ix["OPERATOR_ID"]])
                state = state_code(row[ix["STATE_NAME"]])
                if operator not in wanted or state is None:
                    continue
                key = (operator, _int(row[ix["REPORT_YEAR"]]) or year, state)
                try:
                    miles = _float(row[ix["PARTITOTAL"]])
                except ValueError:
                    if quarantine is not None:
                        quarantine.append(f"mileage {operator} {key[1]} {state}: unreadable PARTITOTAL "
                                          f"{row[ix['PARTITOTAL']]!r}")
                    continue
                totals[key] = totals.get(key, 0.0) + miles
        finally:
            workbook.close()
    return [
        MileageRecord(iri=mileage_iri("hl", op, yr, st), system="hl", operator_iri=operator_iri(op), year=yr,
                      state=st, miles=miles)
        for (op, yr, st), miles in sorted(totals.items())
    ]
