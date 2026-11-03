"""Miles of pipe by system, operator, year and state, and the decade each mile was installed (annual reports:
hazardous liquid Part I, gas transmission and gathering Part J)."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import openpyxl

from phmsa_kg import config
from phmsa_kg.facts.models import DecadeMileage, Incident
from phmsa_kg.ids import mileage_iri, operator_iri
from phmsa_kg.ingest.incidents import ContactDetailsPresent
from phmsa_kg.ingest.operators import Observation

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
SYSTEMS = ("hl", "gt", "gg-a", "gg-b", "gg-c", "gg-offshore")
DECADES = ("unknown", "pre-1940", "1940s", "1950s", "1960s", "1970s", "1980s", "1990s", "2000s", "2010s", "2020s")
BUCKET_NAMES = {"unknown": "UnknownDecade", "pre-1940": "Pre1940",
                **{decade: decade for decade in DECADES[2:]}}  # each decade's ending in kg:onshoreMiles<name>
_SUFFIXES = ("UNKWN", "PRE1940", "194049", "195059", "196069", "197079", "198089", "199099", "200009", "201019",
             "202029")  # the column-name ending for each decade, in DECADES order
HL_FILE, GT_FILE = "annual_hazardous_liquid_{year}.xlsx", "annual_gas_transmission_gathering_{year}.xlsx"
HL_SHEET, GT_SHEET = "HL AR Part I", "GT AR Part J"
NAME_COLUMN = "PARTA2NAMEOFCOMP"  # the company's name, as the report gives it
ROW_COLUMNS = ("REPORT_YEAR", "REPORT_NUMBER", "SUPPLEMENTAL_NUMBER", "OPERATOR_ID", "STATE_NAME", NAME_COLUMN)
OPTIONAL_PREFIX = "PARTJGONC"  # the Type C gathering columns may be missing before 2022, and read as 0
CONTACT_SHEET = "Part N to O"  # each workbook's sheet of who filed the report and who signed it: `HL AR Part N to O`
CONTACT_PREFIXES = ("PARTNPREP", "PARTOPREPSE")  # their names, titles and contact details: empty in the snapshot


@dataclass(frozen=True)
class _Measure:
    """Where one system's miles sit in a sheet. `onshore` is None when none of them are onshore."""

    system: str
    miles: str
    onshore: str | None
    decades: dict[str, tuple[str, ...]]  # onshore miles by decade: the columns that sum into each bucket
    ocs_is_offshore: bool = False  # the sheet has no offshore column, so miles in federal waters (OCS) aren't onshore

    def columns(self) -> set[str]:
        found = {self.miles, *(c for columns in self.decades.values() for c in columns)}
        return found | {self.onshore} if self.onshore else found


def _decades(prefix: str) -> dict[str, tuple[str, ...]]:
    return {decade: (prefix + suffix,) for decade, suffix in zip(DECADES, _SUFFIXES, strict=True)}


_HL = (_Measure("hl", "PARTITOTAL", "PARTITOTAL", {
    "unknown": ("PARTIUNKWN",), "pre-1940": ("PARTIPRE20", "PARTI192029", "PARTI193039"),
    **{decade: ("PARTI" + suffix,) for decade, suffix in zip(DECADES[2:], _SUFFIXES[2:], strict=True)}},
    ocs_is_offshore=True),)
_GT = (
    _Measure("gt", "PARTJTTOTAL", "PARTJTONTOTAL", _decades("PARTJTON")),
    *(_Measure(f"gg-{kind.lower()}", f"PARTJGON{kind}TOTAL", f"PARTJGON{kind}TOTAL", _decades(f"PARTJGON{kind}"))
      for kind in "ABC"),
    _Measure("gg-offshore", "PARTJGOFFTOTAL", None, {}),
)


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


def _number(row: dict, column: str) -> float:
    try:
        return _float(row.get(column))
    except ValueError:
        raise ValueError(f"unreadable {column} {row[column]!r}") from None


def _header(rows: Iterator[tuple]) -> list[str] | None:
    """The first row with more than 3 filled cells, as text: the header, below the title rows."""
    return next(([str(v) if v is not None else "" for v in row] for row in rows
                 if row and sum(v not in (None, "") for v in row) > 3), None)


def _filled(value) -> bool:
    return value is not None and str(value).strip() != ""


def _name(value) -> str | None:
    return str(value).strip() if _filled(value) else None


def _check_contacts(workbook: openpyxl.Workbook, path: Path) -> None:
    """Raise ContactDetailsPresent, naming the workbook and each column, when a column of its `… Part N to O` sheet
    that starts PARTNPREP or PARTOPREPSE holds a value, however small a size the sheet states for itself. A workbook
    without that sheet, or without those columns, raises ValueError: its contact details can't be checked."""
    sheet = next((name for name in workbook.sheetnames if name.endswith(CONTACT_SHEET)), None)
    if sheet:
        workbook[sheet].reset_dimensions()  # openpyxl stops at the size a sheet states: read every row and cell in it
    rows = workbook[sheet].iter_rows(values_only=True) if sheet else iter(())
    people = {i: column for i, column in enumerate(_header(rows) or []) if column.startswith(CONTACT_PREFIXES)}
    if not people:
        raise ValueError(f"{path.name}: no {CONTACT_SHEET} sheet with {' or '.join(CONTACT_PREFIXES)} columns, so its "
                         "contact details can't be checked")
    filled = {i for row in rows for i in people if i < len(row) and _filled(row[i])}
    if filled:
        raise ContactDetailsPresent([f"{path.name} {column}" for i, column in people.items() if i in filled])


def _sheet_rows(path: Path, sheet: str, measures: tuple[_Measure, ...]) -> list[dict]:
    """The sheet's data rows as {column: value}, for the columns the measures and the row identity use. The header
    is the first row with more than 3 filled cells. A missing column raises, except the optional Type C ones. The
    workbook's contact columns are checked first (`_check_contacts`)."""
    wanted = {*ROW_COLUMNS}.union(*(m.columns() for m in measures))
    workbook = openpyxl.load_workbook(path, read_only=True)
    try:
        _check_contacts(workbook, path)
        rows = workbook[sheet].iter_rows(values_only=True)
        header = _header(rows)
        if header is None:
            return []
        missing = sorted(c for c in wanted if c not in header and not c.startswith(OPTIONAL_PREFIX))
        if missing:
            raise ValueError(f"{path.name}, {sheet}: no column {', '.join(missing)}")
        ix = {c: header.index(c) for c in wanted if c in header}
        found = []
        for row in rows:
            row = tuple(row) + (None,) * (len(header) - len(row))
            found.append({c: row[i] for c, i in ix.items()})
        return found
    finally:
        workbook.close()


@dataclass
class _Total:
    miles: float = 0.0
    onshore: float = 0.0
    by_decade: dict[str, float] = field(default_factory=dict)
    reports: set[str] = field(default_factory=set)


def read_decade_mileage(operator_ids: Iterable[int] | None = None, years: range = range(2010, 2026),
                        quarantine: list[str] | None = None,
                        dirs: tuple[Path, Path] = (config.ANNUAL_HL_DIR, config.ANNUAL_GT_DIR),
                        names: list[Observation] | None = None) -> list[DecadeMileage]:
    """Each operator's reported miles per system, year and state, with the onshore miles by decade installed. PHMSA
    files one report per commodity and per interstate/intrastate pipe, so rows are summed. A row that can't be used
    (an unmapped state, a number that won't read, or a report a later supplement replaced) is set aside with a
    reason in `quarantine`, never counted. `operator_ids` None means every operator. Raises `ContactDetailsPresent`,
    before a workbook's rows are read, when a column for the people who filed or signed its reports holds a value.

    `names` collects the company name each row gives its operator, as (operator ID, December 31 of the report year,
    name or None). A row a later supplement replaced gives none, but a row whose state or miles can't be used does:
    the name is still the report's."""
    wanted = None if operator_ids is None else {int(o) for o in operator_ids}
    totals: dict[tuple[str, int, int, str], _Total] = {}

    def note(text: str) -> None:
        if quarantine is not None:
            quarantine.append("mileage " + text)

    sources = ((dirs[0], HL_FILE, HL_SHEET, _HL), (dirs[1], GT_FILE, GT_SHEET, _GT))
    for year in years:
        for directory, file_name, sheet, measures in sources:
            rows: list[tuple[int, dict]] = []
            for row in _sheet_rows(Path(directory) / file_name.format(year=year), sheet, measures):
                operator = _int(row["OPERATOR_ID"])
                if operator is not None and (wanted is None or operator in wanted):
                    rows.append((operator, row))
            latest: dict[str, int] = {}  # a supplement replaces its report: only the highest supplemental counts
            for _, row in rows:
                report = str(row["REPORT_NUMBER"]).strip()
                latest[report] = max(latest.get(report, 0), _int(row["SUPPLEMENTAL_NUMBER"]) or 0)
            for operator, row in rows:
                report, row_year = str(row["REPORT_NUMBER"]).strip(), _int(row["REPORT_YEAR"]) or year
                supplemental = _int(row["SUPPLEMENTAL_NUMBER"]) or 0
                if supplemental < latest[report]:
                    note(f"{operator} {row_year}: repeated report {report}, supplemental {supplemental} "
                         f"(supplemental {latest[report]} kept)")
                    continue
                if names is not None:
                    names.append((operator, date(row_year, 12, 31), _name(row[NAME_COLUMN])))
                state = state_code(row["STATE_NAME"])
                if state is None:
                    note(f"{operator} {row_year}: unmapped state {row['STATE_NAME']!r}")
                    continue
                found = []
                try:
                    for m in measures:
                        onshore_column = None if m.ocs_is_offshore and state == "OCS" else m.onshore
                        found.append((m.system, _number(row, m.miles),
                                      _number(row, onshore_column) if onshore_column else 0.0,
                                      {decade: sum(_number(row, c) for c in columns)
                                       for decade, columns in m.decades.items()} if onshore_column else {}))
                except ValueError as exc:
                    note(f"{operator} {row_year} {state}: {exc}")
                    continue
                for system, miles, onshore, by_decade in found:
                    if not (miles or onshore or any(by_decade.values())):
                        continue
                    total = totals.setdefault((system, operator, row_year, state), _Total())
                    total.miles += miles
                    total.onshore += onshore
                    for decade, value in by_decade.items():
                        total.by_decade[decade] = total.by_decade.get(decade, 0.0) + value
                    total.reports.add(report)
    return [
        DecadeMileage(iri=mileage_iri(system, operator, year, state), system=system,
                      operator_iri=operator_iri(operator), year=year, state=state, miles=t.miles,
                      onshore_miles=t.onshore,
                      by_decade={d: t.by_decade[d] for d in DECADES if t.by_decade.get(d)}, reports=sorted(t.reports))
        for (system, operator, year, state), t in sorted(totals.items(), key=lambda kv: (SYSTEMS.index(kv[0][0]),
                                                                                         *kv[0][1:]))
        if t.miles > 0
    ]


def mileage_unit(incident: Incident, units: set[str], latest_year: int = 2025) -> str | None:
    """The mileage record an incident belongs to: its system's miles for the operator, state and year (2025 for
    later years, which have no annual report yet). Only line-pipe incidents have one, and only in a system with
    mileage: hl, gt, or gathering of type a, b or c. None when no such record exists."""
    if not incident.line_pipe or incident.state is None:
        return None
    system: str
    if incident.system in ("hl", "gt"):
        system = incident.system
    elif incident.system == "gg" and incident.gathering_type in ("a", "b", "c"):
        system = f"gg-{incident.gathering_type}"
    else:
        return None
    operator_id = int(incident.operator_iri.rsplit("/", 1)[1])
    iri = mileage_iri(system, operator_id, min(incident.date.year, latest_year), incident.state)
    return iri if iri in units else None
