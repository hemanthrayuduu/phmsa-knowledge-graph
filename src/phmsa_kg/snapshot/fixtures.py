"""The CI fixtures: two operators' rows of every source the build reads, in the snapshot's layout, so that a build and
its independent verification run without the snapshot and the joins between the sources stay intact.

`phmsa-kg snapshot fixtures` writes them from the installed snapshot to `tests/fixtures/data/`, which is committed. The
snapshot has no contact details, and a fixture refuses any: a contact column holding a value stops it.
"""

from __future__ import annotations

import bisect
import contextlib
import csv
import hashlib
import io
import json
import shutil
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from xml.etree.ElementTree import ElementTree as XmlTree

import openpyxl
from defusedxml import ElementTree

from phmsa_kg import config
from phmsa_kg.ingest.enforcement import parse_citation, split_list
from phmsa_kg.ingest.incidents import CONTACT_COLUMNS, ContactDetailsPresent
from phmsa_kg.ingest.mileage import CONTACT_PREFIXES, CONTACT_SHEET, GT_D_SHEET, GT_SHEET, HL_D_SHEET, HL_SHEET
from phmsa_kg.snapshot.verify import load_snapshot, verify_snapshot

FIXTURES_DIR = config.ROOT / "tests" / "fixtures" / "data"
OPERATORS = (11169, 31604)  # Enbridge (hazardous liquid) and Equitrans Midstream (gas transmission and gathering)
OUTLINE_PARTS = range(190, 200)  # the pipeline safety parts: the outline keeps only these
PARTS = ("191", "192", "195")  # the parts whose text, and dated wordings, the build reads


def _operator(value) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _filled(value) -> bool:
    return value is not None and str(value).strip() != ""


def _contact(column: str) -> bool:
    """An incident file's contact column, or a `Part N to O` column for the people who filed or signed a report."""
    return column in CONTACT_COLUMNS or column.startswith(CONTACT_PREFIXES)


def copy_workbook(source: Path, target: Path, sheets: Iterable[str], operators: set[int]) -> None:
    """Copy the named sheets, and the `Part N to O` sheet when there is one, keeping the rows above the header (the
    first row with more than 3 filled cells), the header, and the operators' rows, with every column. Raises
    ContactDetailsPresent, writing nothing, when a contact column of a kept row holds a value."""
    book = openpyxl.load_workbook(source, read_only=True)
    copy = openpyxl.Workbook(write_only=True)
    filled: set[str] = set()
    try:
        names = [name for name in book.sheetnames if name in set(sheets) or name.endswith(CONTACT_SHEET)]
        missing = set(sheets) - set(names)
        if missing:
            raise KeyError(f"{source.name} has no sheet {', '.join(sorted(missing))}")
        for name in names:
            sheet = book[name]
            sheet.reset_dimensions()  # read every row, whatever size the sheet states for itself
            out = copy.create_sheet(name)
            header: list[str] | None = None
            for row in sheet.iter_rows(values_only=True):
                if header is None:
                    out.append(row)
                    if sum(_filled(v) for v in row) > 3:
                        header = [str(v) if v is not None else "" for v in row]
                        at = header.index("OPERATOR_ID")
                    continue
                if at < len(row) and _operator(row[at]) in operators:
                    filled |= {f"{source.name} {name} {column}" for column, value in zip(header, row)
                               if _contact(column) and _filled(value)}
                    out.append(row)
        if filled:
            raise ContactDetailsPresent(sorted(filled))
    except BaseException:
        # finish the write-only sheets by saving the copy to memory and dropping it; never mask the refusal
        with contextlib.suppress(Exception):
            copy.save(io.BytesIO())
        raise
    finally:
        book.close()
    target.parent.mkdir(parents=True, exist_ok=True)
    copy.save(target)


def _opened(value: str) -> date | None:
    try:
        return datetime.strptime(value.strip(), "%m/%d/%y").date()
    except ValueError:
        return None  # the build sets such a case aside


def copy_cases(source: Path, target: Path, operators: set[int]) -> dict[str, set[date]]:
    """Copy the enforcement export's header and the operators' case lines, byte for byte. Returns the section numbers
    those cases cite, each with the days the cases citing it opened. A field may be quoted, as in `"195.402, 195.583"`."""
    lines = source.read_bytes().splitlines(keepends=True)

    def fields(line: bytes) -> list[str]:
        return next(csv.reader([line.decode("latin-1").rstrip("\r\n")], delimiter="\t"))

    header = fields(lines[0])
    at, cited_at, opened_at = header.index("Operator_ID"), header.index("Cited_Regulations"), header.index("Opened_Date")
    kept = [lines[0]]
    cited: dict[str, set[date]] = {}
    for line in lines[1:]:
        row = fields(line)
        if _operator(row[at].strip()) in operators:
            kept.append(line)
            opened = _opened(row[opened_at])
            for token in split_list(row[cited_at].strip()):
                section = parse_citation(token)[0]
                if section and opened:
                    cited.setdefault(section, set()).add(opened)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"".join(kept))
    return cited


def trim_dated_parts(source: Path, target: Path, data_raw: Path, cited: dict[str, set[date]]) -> None:
    """Copy the dated wordings of each cited section that were in force when a case citing it opened (the latest
    version from that day or before, or the oldest for a case that predates them all), each dated file holding just
    those sections. The build links each citation to the version in force when its case opened, so these keep every
    link; the section's other versions are listed without their text."""
    for part in PARTS:
        versions = data_raw / config.part_versions_file(part).relative_to(config.RAW_DIR)
        days: dict[str, set[str]] = {}  # each cited section's version dates, as the version list gives them
        for entry in json.loads(versions.read_text())["content_versions"]:
            if entry["type"] == "section" and entry["identifier"] in cited:
                days.setdefault(entry["identifier"], set()).add(entry["date"])
        wanted: dict[str, set[str]] = {}  # each dated file's sections to keep
        for section, found in days.items():
            ordered = sorted(found)
            for opened in cited[section]:
                before = bisect.bisect_right(ordered, opened.isoformat())
                wanted.setdefault(ordered[before - 1] if before else ordered[0], set()).add(section)
        for day, sections in sorted(wanted.items()):
            path = source / f"part-{part}" / f"{day}.xml"
            if not path.is_file():
                continue
            root = ElementTree.parse(path).getroot()
            for parent in list(root.iter()):
                for child in list(parent):
                    if child.tag == "DIV9" or (child.tag == "DIV8" and child.get("N") not in sections):
                        parent.remove(child)  # appendices, and the sections not wanted
            (target / f"part-{part}").mkdir(parents=True, exist_ok=True)
            XmlTree(root).write(target / f"part-{part}" / f"{day}.xml", encoding="utf-8", xml_declaration=True)


def trim_outline(node: dict) -> dict | None:
    """The eCFR outline with only Parts 190 to 199 under it, or None when the node holds none of them."""
    if node.get("type") == "part":
        identifier = str(node.get("identifier"))
        return node if identifier.isdigit() and int(identifier) in OUTLINE_PARTS else None
    children = [kept for child in node.get("children") or [] if (kept := trim_outline(child)) is not None]
    return {**node, "children": children} if children else None


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def make_fixtures(data_dir: Path = config.DATA_DIR, out_dir: Path = FIXTURES_DIR,
                  operators: tuple[int, ...] = OPERATORS) -> None:
    """Write `out_dir/raw/` from the snapshot in `data_dir`, in the snapshot's layout:

    - incidents: both files, with every column but only these operators' rows (contact columns empty)
    - annual reports: each year's workbook, with just the sheets the readers use (Part I or J, Part D, and Part N to
      O), and only these operators' rows
    - enforcement: these operators' case lines
    - final orders: the sample's manifest only, never an order's text
    - eCFR: the three parts and their version lists unchanged; the dated wordings trimmed to the sections these cases
      cite, as they read when each case opened (`trim_dated_parts`), and the outline to Parts 190 to 199

    Then `SHA256SUMS` and `snapshot.json`, tagged `fixtures-<the snapshot's tag>`. The snapshot is checked against
    its own SHA256SUMS first, and a contact column holding a value stops the fixtures before those two are written.
    """
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    verify_snapshot(data_dir, config.BUILD_SOURCES)  # raises SnapshotMismatch: only checked files are copied
    snapshot = load_snapshot(data_dir)
    wanted = {int(o) for o in operators}
    source_raw, target_raw = data_dir / "raw", out_dir / "raw"
    for stale in ("SHA256SUMS", "snapshot.json"):  # first, so fixtures that stop half-written can't be built from
        (out_dir / stale).unlink(missing_ok=True)
    if target_raw.exists():
        shutil.rmtree(target_raw)

    def paths(path: Path) -> tuple[Path, Path]:
        relative = path.relative_to(config.RAW_DIR)
        return source_raw / relative, target_raw / relative

    for path, sheet in config.INCIDENT_FILES.values():
        copy_workbook(*paths(path), [sheet], wanted)
    for directory, sheets in ((config.ANNUAL_HL_DIR, (HL_SHEET, HL_D_SHEET)),
                              (config.ANNUAL_GT_DIR, (GT_SHEET, GT_D_SHEET))):
        source, target = paths(directory)
        for workbook in sorted(source.glob("annual_*.xlsx")):
            copy_workbook(workbook, target / workbook.name, sheets, wanted)
    cited = copy_cases(*paths(config.ENFORCEMENT_FILE), wanted)
    for part in PARTS:
        for path in (config.part_xml(part), config.part_versions_file(part)):
            source, target = paths(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    trim_dated_parts(*paths(config.ECFR_VERSIONS_DIR), source_raw, cited)
    source, target = paths(config.FINAL_ORDERS_DIR / "manifest.csv")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)  # the order texts stay out: the manifest alone gives each case its FinalOrder
    source, target = paths(config.TOC_FILE)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(trim_outline(json.loads(source.read_text()))))

    names = sorted(path.relative_to(out_dir).as_posix() for path in target_raw.rglob("*") if path.is_file())
    sources = {}
    for name, found in snapshot.sources.items():
        listed = [p for p in found.paths if any(n == p or (p.endswith("/") and n.startswith(p)) for n in names)]
        if listed:
            sources[name] = {"as_of": found.as_of.isoformat(), "paths": listed}
    (out_dir / "SHA256SUMS").write_text("".join(f"{_sha256(out_dir / name)}  {name}\n" for name in names))
    (out_dir / "snapshot.json").write_text(json.dumps({"tag": f"fixtures-{snapshot.tag}", "sources": sources},
                                                      indent=2) + "\n")
