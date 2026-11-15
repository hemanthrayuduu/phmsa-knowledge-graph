"""Miles of pipe by system, operator, year and state, and the decade each mile was installed (annual reports:
hazardous liquid Part I, gas transmission and gathering Part J), and by system, operator and year, the material
(Part D of the hazardous liquid Parts A to E, and of the gas Parts A to D)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import openpyxl

from phmsa_kg import config
from phmsa_kg.facts.models import DecadeMileage, Incident, MaterialMileage
from phmsa_kg.ids import material_mileage_iri, mileage_iri, operator_iri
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
MATERIALS = ("steel-cp-bare", "steel-cp-coated", "steel-unprotected-bare", "steel-unprotected-coated", "cast-iron",
             "wrought-iron", "plastic", "composite", "other")
MATERIAL_NAMES = {"steel-cp-bare": "SteelCpBare", "steel-cp-coated": "SteelCpCoated",
                  "steel-unprotected-bare": "SteelUnprotectedBare", "steel-unprotected-coated": "SteelUnprotectedCoated",
                  "cast-iron": "CastIron", "wrought-iron": "WroughtIron", "plastic": "Plastic", "composite": "Composite",
                  "other": "OtherMaterial"}  # each material's ending in kg:onshoreMiles<name>
_MATERIAL_CODES = ("CPB", "CPC", "CUB", "CUC", "CI", "WI", "P", "C", "O")  # the column-name ending for each material
HL_FILE, GT_FILE = "annual_hazardous_liquid_{year}.xlsx", "annual_gas_transmission_gathering_{year}.xlsx"
HL_SHEET, GT_SHEET = "HL AR Part I", "GT AR Part J"
HL_D_SHEET, GT_D_SHEET = "HL AR Part A to E", "GT AR Part A to D"
NAME_COLUMN = "PARTA2NAMEOFCOMP"  # the company's name, as the report gives it
ROW_COLUMNS = ("REPORT_YEAR", "REPORT_NUMBER", "SUPPLEMENTAL_NUMBER", "OPERATOR_ID", "STATE_NAME", NAME_COLUMN)
STATE_COLUMN = "STATE_NAME"  # Part D has none: its miles are by operator and year
OPTIONAL_PREFIX = ("PARTJGONC",)  # the Type C gathering columns may be missing, and read as 0
TYPE_C_FIRST_YEAR = 2022  # Part D's Type C columns may be missing before this year, and read as 0
OPTIONAL_D_PREFIXES = ("PARTDGONTC", "PARTDGONCTOTAL")
CONTACT_SHEET = "Part N to O"  # each workbook's sheet of who filed the report and who signed it: `HL AR Part N to O`
CONTACT_PREFIXES = ("PARTNPREP", "PARTOPREPSE")  # their names, titles and contact details: empty in the snapshot


@dataclass(frozen=True)
class _Measure:
    """Where one system's miles sit in a sheet. `onshore` is None when none of them are onshore."""

    system: str
    miles: str
    onshore: str | None
    buckets: dict[str, tuple[str, ...]]  # onshore miles by decade or material: the columns that sum into each
    ocs_is_offshore: bool = False  # the sheet has no offshore column, so miles in federal waters (OCS) aren't onshore

    def columns(self) -> set[str]:
        found = {self.miles, *(c for columns in self.buckets.values() for c in columns)}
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


_HL_D = (_Measure("hl", "PARTDTOTALMILES", "PARTDONTOTAL", {
    material: ("PARTDON" + code,) for material, code in zip(
        ("steel-cp-bare", "steel-cp-coated", "steel-unprotected-bare", "steel-unprotected-coated", "plastic", "other"),
        ("CPB", "CPC", "CUB", "CUC", "CUP", "CUO"), strict=True)}),)
_GT_D = (
    _Measure("gt", "PARTDTTOTAL", "PARTDTONTOTAL",
             {m: ("PARTDTON" + c,) for m, c in zip(MATERIALS, _MATERIAL_CODES, strict=True)}),
    *(_Measure(f"gg-{kind.lower()}", f"PARTDGON{kind}TOTAL", f"PARTDGON{kind}TOTAL",
               {m: (f"PARTDGONT{kind}" + c,) for m, c in zip(MATERIALS, _MATERIAL_CODES, strict=True)})
      for kind in "ABC"),
    _Measure("gg-offshore", "PARTDGOFFTOTAL", None, {}),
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


def _sheet_rows(path: Path, sheet: str, measures: tuple[_Measure, ...], optional: tuple[str, ...] = (),
                by_state: bool = True) -> list[dict]:
    """The sheet's data rows as {column: value}, for the columns the measures and the row identity use. The header
    is the first row with more than 3 filled cells. A missing column raises, except the optional ones (those that
    start with a prefix in `optional`), which read as blank. Part D has no state column: `by_state` False leaves it
    out. The workbook's contact columns are checked first (`_check_contacts`)."""
    wanted = {c for c in ROW_COLUMNS if by_state or c != STATE_COLUMN}.union(*(m.columns() for m in measures))
    workbook = openpyxl.load_workbook(path, read_only=True)
    try:
        _check_contacts(workbook, path)
        workbook[sheet].reset_dimensions()  # read every row, however small a size the sheet states for itself
        rows = workbook[sheet].iter_rows(values_only=True)
        header = _header(rows)
        if header is None:
            return []
        missing = sorted(c for c in wanted if c not in header and not c.startswith(optional))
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
    buckets: dict[str, float] = field(default_factory=dict)
    reports: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class _Source:
    """One workbook's sheet: the files in `directory` are named by `file_name`, and `optional` gives the column
    prefixes that may be missing in a report year."""

    directory: Path
    file_name: str
    sheet: str
    measures: tuple[_Measure, ...]
    optional: Callable[[int], tuple[str, ...]]


def _totals(sources: tuple[_Source, ...], years: range, wanted: set[int] | None, quarantine: list[str] | None,
            names: list[Observation] | None, by_state: bool) -> dict[tuple, _Total]:
    """The summed miles for each (system, operator, report year, state), or without the state when `by_state` is
    False. A row that can't be used is set aside with a reason in `quarantine`, never counted."""
    totals: dict[tuple, _Total] = {}

    def note(text: str) -> None:
        if quarantine is not None:
            quarantine.append("mileage " + text)

    for year in years:
        for source in sources:
            path = Path(source.directory) / source.file_name.format(year=year)
            rows: list[tuple[int, dict]] = []
            for row in _sheet_rows(path, source.sheet, source.measures, source.optional(year), by_state):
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
                try:
                    year_end = date(row_year, 12, 31)
                except (ValueError, OverflowError):
                    note(f"{operator}: unreadable report year {row_year}")
                    continue
                if names is not None:
                    names.append((operator, year_end, _name(row[NAME_COLUMN])))
                state = state_code(row[STATE_COLUMN]) if by_state else None
                if by_state and state is None:
                    note(f"{operator} {row_year}: unmapped state {row[STATE_COLUMN]!r}")
                    continue
                found = []
                try:
                    for m in source.measures:
                        onshore_column = None if m.ocs_is_offshore and state == "OCS" else m.onshore
                        found.append((m.system, _number(row, m.miles),
                                      _number(row, onshore_column) if onshore_column else 0.0,
                                      {bucket: sum(_number(row, c) for c in columns)
                                       for bucket, columns in m.buckets.items()} if onshore_column else {}))
                except ValueError as exc:
                    note(f"{operator} {row_year}{' ' + state if state else ''}: {exc}")
                    continue
                for system, miles, onshore, buckets in found:
                    if not (miles or onshore or any(buckets.values())):
                        continue
                    key = (system, operator, row_year, *((state,) if by_state else ()))
                    total = totals.setdefault(key, _Total())
                    total.miles += miles
                    total.onshore += onshore
                    for bucket, value in buckets.items():
                        total.buckets[bucket] = total.buckets.get(bucket, 0.0) + value
                    total.reports.add(report)
    return totals


def _ordered(totals: dict[tuple, _Total]) -> list[tuple[tuple, _Total]]:
    """The totals with miles above zero, by system (in SYSTEMS order), then operator, year and state."""
    return [(key, t) for key, t in sorted(totals.items(), key=lambda kv: (SYSTEMS.index(kv[0][0]), *kv[0][1:]))
            if t.miles > 0]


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
    sources = (_Source(dirs[0], HL_FILE, HL_SHEET, _HL, lambda year: OPTIONAL_PREFIX),
               _Source(dirs[1], GT_FILE, GT_SHEET, _GT, lambda year: OPTIONAL_PREFIX))
    wanted = None if operator_ids is None else {int(o) for o in operator_ids}
    totals = _totals(sources, years, wanted, quarantine, names, by_state=True)
    return [
        DecadeMileage(iri=mileage_iri(system, operator, year, state), system=system,
                      operator_iri=operator_iri(operator), year=year, state=state, miles=t.miles,
                      onshore_miles=t.onshore,
                      by_decade={d: t.buckets[d] for d in DECADES if t.buckets.get(d)}, reports=sorted(t.reports))
        for (system, operator, year, state), t in _ordered(totals)
    ]


def read_material_mileage(operator_ids: Iterable[int] | None = None, years: range = range(2010, 2026),
                          quarantine: list[str] | None = None,
                          dirs: tuple[Path, Path] = (config.ANNUAL_HL_DIR, config.ANNUAL_GT_DIR),
                          names: list[Observation] | None = None) -> list[MaterialMileage]:
    """Each operator's reported miles per system and year, with the onshore miles by pipe material (Part D). The
    rows are summed and set aside as in `read_decade_mileage`, but Part D has no state. The gas Type C gathering
    columns may be missing before 2022 and read as 0; any other missing column raises."""
    def optional(year: int) -> tuple[str, ...]:
        return OPTIONAL_D_PREFIXES if year < TYPE_C_FIRST_YEAR else ()

    sources = (_Source(dirs[0], HL_FILE, HL_D_SHEET, _HL_D, lambda year: ()),
               _Source(dirs[1], GT_FILE, GT_D_SHEET, _GT_D, optional))
    wanted = None if operator_ids is None else {int(o) for o in operator_ids}
    totals = _totals(sources, years, wanted, quarantine, names, by_state=False)
    return [
        MaterialMileage(iri=material_mileage_iri(system, operator, year), system=system,
                        operator_iri=operator_iri(operator), year=year, miles=t.miles, onshore_miles=t.onshore,
                        by_material={m: t.buckets[m] for m in MATERIALS if t.buckets.get(m)},
                        reports=sorted(t.reports))
        for (system, operator, year), t in _ordered(totals)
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
