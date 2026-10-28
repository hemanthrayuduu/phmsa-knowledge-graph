"""Remove names, e-mail addresses and phone numbers from a staged snapshot's narratives and order texts.

Names are found by their honorific and reviewed once: each candidate goes to a review list in `private/`, the reviewer
marks it `scrub` or `keep`, and the reviewed spans become `[NAME]`. E-mail addresses and phone numbers are removed
without review, with the markers data-2026-10 used. A workbook keeps every cell but the narratives that change.
"""

from __future__ import annotations

import csv
import re
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from itertools import takewhile, zip_longest
from pathlib import Path
from xml.sax.saxutils import escape

import openpyxl
import pandas as pd
from defusedxml import ElementTree
from openpyxl.utils import get_column_letter
from pydantic import BaseModel

NAME = "[NAME]"
# An honorific in any case, then a name: one word in capitals, as narratives write it, or one to three title-case
# words on one line, as letters write it. An initial such as `S.` counts as a word.
HONORIFIC = re.compile(r"\b(?i:MR|MRS|MS|MISS|DR)\.?\s+(?:[A-Z][A-Z'\-]+(?![A-Za-z])"
                       r"|(?:[A-Z][a-z][A-Za-z'\-]*|[A-Z]\.)(?: +(?:[A-Z][a-z][A-Za-z'\-]*|[A-Z]\.)){0,2})")
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
# A US number: (713) 555-0100, 713-555-0100, 713.555.0100 or 713 555 0100. Report numbers, dates and dockets don't fit.
PHONE = re.compile(r"(?:(?<!\w)\(\d{3}\) ?|\b\d{3}[-. ])\d{3}[-. ]\d{4}\b")

NARRATIVES = {  # each incident file, and the sheet that holds its narratives
    "raw/PHMSA_Pipeline_Safety_Flagged_Incidents/hl2010toPresent.xlsx": "hl2010toPresent",
    "raw/PHMSA_Pipeline_Safety_Flagged_Incidents/gtggungs2010toPresent.xlsx": "gtggungs2010toPresent",
}
KEY_COLUMN, TEXT_COLUMN = "REPORT_NUMBER", "NARRATIVE"
ORDERS = "raw/final_orders_sample"
REVIEW_COLUMNS = ["source", "key", "match", "context", "replace", "decision"]


class NameHit(BaseModel):
    """A name candidate: the file it is in, the record, what matched, and the text around it."""

    source: str  # a file under raw/
    key: str  # the report number, or the order's CPF
    match: str
    context: str  # up to 60 characters either side


class ScrubIncomplete(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("The name and contact scrub isn't complete:\n" + "\n".join(f"  {p}" for p in problems))
        self.problems = problems


def find_names(records: Iterable[tuple[str, str, str]]) -> list[NameHit]:
    """Every honorific candidate in the `(source, key, text)` records, in order."""
    return [NameHit(source=source, key=key, match=found.group(0),
                    context=text[max(0, found.start() - 60):found.end() + 60])
            for source, key, text in records for found in HONORIFIC.finditer(text)]


def scrub_text(text: str, spans: Iterable[str]) -> str:
    """`text` with each span, where it stands as whole words, replaced by [NAME], the longest span first; then each
    e-mail address and phone number replaced by `[email removed]` or `[phone removed]`."""
    for span in sorted({span for span in spans if span.strip()}, key=lambda span: (-len(span), span)):
        text = re.sub(rf"(?<!\w){re.escape(span)}(?!\w)", NAME, text)
    return PHONE.sub("[phone removed]", EMAIL.sub("[email removed]", text))


def write_review(hits: Iterable[NameHit], path: Path) -> None:
    """Write the review list. `replace` starts as the match, and `decision` is left for the reviewer."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, REVIEW_COLUMNS)
        writer.writeheader()
        writer.writerows({**hit.model_dump(), "replace": hit.match, "decision": ""} for hit in hits)


def _reviewed(path: Path) -> list[dict[str, str]]:
    """The review list's rows, each decided: `scrub` with a span to replace, or `keep`."""
    with Path(path).open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        row["decision"] = row["decision"].strip().lower()
    undecided = [f"{path} row {number}: decide scrub (with a span to replace) or keep"
                 for number, row in enumerate(rows, start=2)  # row 1 is the header
                 if row["decision"] not in ("scrub", "keep")
                 or (row["decision"] == "scrub" and not row["replace"].strip())]
    if undecided:
        raise ScrubIncomplete(undecided)
    return rows


def read_review(path: Path) -> dict[tuple[str, str], list[str]]:
    """The spans the review scrubs, by `(source, key)`."""
    spans: dict[tuple[str, str], list[str]] = defaultdict(list)
    for row in _reviewed(path):
        if row["decision"] == "scrub":
            spans[row["source"], row["key"]].append(row["replace"])
    return dict(spans)


def read_keeps(path: Path) -> set[tuple[str, str, str]]:
    """The candidates the review keeps, as `(source, key, match)`."""
    return {(row["source"], row["key"], row["match"]) for row in _reviewed(path) if row["decision"] == "keep"}


def check_privacy(records: Iterable[tuple[str, str, str]], keeps: set[tuple[str, str, str]]) -> None:
    """Raise ScrubIncomplete naming each e-mail address and phone number left in the records, and each name candidate
    that isn't a reviewed keep. A release checks the staged texts this way first."""
    problems: list[str] = []
    for source, key, text in records:
        problems += [f"{source} {key}: an e-mail address" for _ in EMAIL.finditer(text)]
        problems += [f"{source} {key}: a phone number" for _ in PHONE.finditer(text)]
        problems += [f"{source} {key}: {hit.match!r} is not a reviewed keep"
                     for hit in find_names([(source, key, text)]) if (source, key, hit.match) not in keeps]
    if problems:
        raise ScrubIncomplete(problems)


def staged_texts(stage_dir: Path) -> Iterator[tuple[str, str, str]]:
    """`(source, key, text)` for each narrative of the incident files, then each order text, in `stage_dir`."""
    stage_dir = Path(stage_dir)
    for source, sheet in NARRATIVES.items():
        rows = pd.read_excel(stage_dir / source, sheet_name=sheet, dtype=str, usecols=[KEY_COLUMN, TEXT_COLUMN])
        for key, text in zip(rows[KEY_COLUMN], rows[TEXT_COLUMN]):
            if isinstance(text, str):
                yield source, key, text
    for path in sorted((stage_dir / ORDERS).glob("*.txt")):
        yield f"{ORDERS}/{path.name}", path.stem, path.read_text(encoding="utf-8")


def apply_review(stage_dir: Path, spans: dict[tuple[str, str], list[str]]) -> dict[str, int]:
    """Scrub the staged narratives and order texts in place: the review's spans, and contact details everywhere.

    Returns how many narratives or texts changed, by incident file and for the order folder.
    """
    stage_dir = Path(stage_dir)
    changed: dict[str, int] = {}
    for source, sheet in NARRATIVES.items():
        path = stage_dir / source
        scrubbed = stage_dir / f"{path.name}.scrubbed"  # outside raw/, so an interrupted run never reaches a release
        names = {key: found for (where, key), found in spans.items() if where == source}
        changed[source] = scrub_workbook(path, scrubbed, sheet, KEY_COLUMN, TEXT_COLUMN, names)
        if changed[source]:
            scrubbed.replace(path)
        else:
            scrubbed.unlink()
    changed[ORDERS] = 0
    for path in sorted((stage_dir / ORDERS).glob("*.txt")):
        text = path.read_text(encoding="utf-8")
        new = scrub_text(text, spans.get((f"{ORDERS}/{path.name}", path.stem), []))
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed[ORDERS] += 1
    return changed


_CELL = re.compile(rb"<c\b([^>]*?)(?:/>|>(.*?)</c>)", re.DOTALL)  # a cell: its attributes, then what it holds
_VALUE = re.compile(rb"<v>([^<]*)</v>")
_INLINE = re.compile(rb"<is>.*?</is>", re.DOTALL)
_ENTRY = re.compile(rb"<si>.*?</si>|<si/>", re.DOTALL)  # an entry of the shared-string table
_RELATIONSHIP = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
_SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheet"
_SHEET_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _attribute(cell: re.Match[bytes], name: bytes) -> str | None:
    found = re.search(rb'(?:^|\s)' + name + rb'="([^"]*)"', cell.group(1))
    return found.group(1).decode() if found else None


def _cells(sheet_xml: bytes) -> Iterator[tuple[str, int, re.Match[bytes]]]:
    """Each cell of a worksheet: its column letters, its row number and its match."""
    for cell in _CELL.finditer(sheet_xml):
        ref = re.fullmatch(r"([A-Z]+)(\d+)", _attribute(cell, b"r") or "")
        if ref:
            yield ref.group(1), int(ref.group(2)), cell


def _shared(cell: re.Match[bytes]) -> re.Match[bytes] | None:
    """The <v> of a shared-string cell, which holds its index into the table; None for any other cell."""
    return _VALUE.search(cell.group(2) or b"") if _attribute(cell, b"t") == "s" else None


def _text(element: bytes) -> str:
    """The text of a shared-string entry or an inline string, as openpyxl reads it: its <t>, then each run's <t>."""
    node = ElementTree.fromstring(element)
    return "".join(t.text or "" for t in [*node.findall("t"), *node.findall("r/t")])


def _value(cell: re.Match[bytes], entries: list[bytes]) -> str | None:
    """A cell's value as text: a shared or inline string's text, or the number as written. None when empty."""
    if (index := _shared(cell)) is not None:
        return _text(entries[int(index.group(1))])
    if _attribute(cell, b"t") == "inlineStr":
        inline = _INLINE.search(cell.group(2) or b"")
        return _text(inline.group(0)) if inline else None
    value = _VALUE.search(cell.group(2) or b"")
    return ElementTree.fromstring(value.group(0)).text if value else None


def _string(tag: bytes, text: str) -> bytes:
    """A shared-string entry (`si`) or an inline string (`is`) holding `text`."""
    escaped = escape(text).replace("\r", "&#13;").encode()  # a raw CR would be read back as part of a line end
    return b'<%s><t xml:space="preserve">%s</t></%s>' % (tag, escaped, tag)


def _splice(data: bytes, edits: Iterable[tuple[int, int, bytes]]) -> bytes:
    """`data` with each `(start, end)` range replaced; the ranges don't overlap."""
    pieces, last = [], 0
    for start, end, new in sorted(edits):
        pieces += [data[last:start], new]
        last = end
    return b"".join([*pieces, data[last:]])


def _parts(parts: dict[str, bytes], sheet: str) -> tuple[str, list[str], str | None]:
    """The part that holds `sheet`, every worksheet part, and the shared-string table's part (None without one)."""
    targets = {}
    for relationship in ElementTree.fromstring(parts["xl/_rels/workbook.xml.rels"]).iter(_RELATIONSHIP):
        target = relationship.get("Target")
        targets[relationship.get("Id")] = (relationship.get("Type").rsplit("/", 1)[1],
                                           target.lstrip("/") if target.startswith("/") else f"xl/{target}")
    named = [s.get(_SHEET_ID) for s in ElementTree.fromstring(parts["xl/workbook.xml"]).iter(_SHEET)
             if s.get("name") == sheet]
    if not named:
        raise KeyError(f"no sheet named {sheet!r}")
    worksheets = [part for kind, part in targets.values() if kind == "worksheet"]
    table = next((part for kind, part in targets.values() if kind == "sharedStrings"), None)
    return targets[named[0]][1], worksheets, table


def scrub_workbook(src: Path, dst: Path, sheet: str, key_column: str, text_column: str,
                   spans: dict[str, list[str]]) -> int:
    """Copy workbook `src` to `dst` with each narrative of `sheet` scrubbed by `scrub_text`: its row's spans, keyed by
    the key column's value, become [NAME], and e-mail addresses and phone numbers their markers.

    Only the strings of the narratives that change are rewritten. A shared string that another cell also uses stays as
    it is, and the narrative gets a new string appended to the table. Every other zip member is copied unchanged, in
    the same order and with the same compression method. Returns the number of cells changed.
    """
    with zipfile.ZipFile(src) as book:
        members, comment = book.infolist(), book.comment
        parts = {member.filename: book.read(member) for member in members}
    sheet_part, worksheets, table_part = _parts(parts, sheet)
    table = parts[table_part] if table_part else b""
    found = list(_ENTRY.finditer(table))
    entries = [entry.group(0) for entry in found]
    uses = Counter(int(index.group(1)) for part in worksheets for _, _, cell in _cells(parts[part])
                   if (index := _shared(cell)) is not None)  # how many cells, in any sheet, use each string

    sheet_xml = parts[sheet_part]
    header = {_value(cell, entries): column for column, _, cell in takewhile(lambda c: c[1] == 1, _cells(sheet_xml))}
    if key_column not in header or text_column not in header:
        raise KeyError(f"{src}: sheet {sheet!r} needs the columns {key_column} and {text_column}")
    keys: dict[int, str | None] = {}
    narratives: list[tuple[int, re.Match[bytes]]] = []
    for column, row, cell in _cells(sheet_xml):
        if row > 1 and column == header[key_column]:
            keys[row] = _value(cell, entries)
        elif row > 1 and column == header[text_column]:
            narratives.append((row, cell))

    sheet_edits: list[tuple[int, int, bytes]] = []
    table_edits: list[tuple[int, int, bytes]] = []
    appended: list[bytes] = []
    changed = 0
    for row, cell in narratives:
        index = _shared(cell)
        inline = _INLINE.search(cell.group(2) or b"") if _attribute(cell, b"t") == "inlineStr" else None
        if index is None and inline is None:
            continue  # empty, or a number: no text to scrub
        old = _value(cell, entries) or ""
        new = scrub_text(old, spans.get(keys.get(row) or "", []))
        if new == old:
            continue
        changed += 1
        start = cell.start(2)
        if inline is not None:  # an inline string, rewritten in the sheet
            sheet_edits.append((start + inline.start(), start + inline.end(), _string(b"is", new)))
        elif index is not None and uses[int(index.group(1))] == 1:  # the narrative's own string, rewritten in place
            entry = found[int(index.group(1))]
            table_edits.append((entry.start(), entry.end(), _string(b"si", new)))
        elif index is not None:  # a string other cells use too: the narrative points at a new one instead
            appended.append(_string(b"si", new))
            sheet_edits.append((start + index.start(), start + index.end(),
                                b"<v>%d</v>" % (len(entries) + len(appended) - 1)))
    if appended:
        end = table.rindex(b"</sst>")
        table_edits.append((end, end, b"".join(appended)))
        opening = re.search(rb"<sst\b[^>]*>", table)
        unique = re.search(rb'uniqueCount="(\d+)"', opening.group(0)) if opening else None
        if opening and unique:
            table_edits.append((opening.start() + unique.start(1), opening.start() + unique.end(1),
                                b"%d" % (len(entries) + len(appended))))
    if sheet_edits:
        parts[sheet_part] = _splice(sheet_xml, sheet_edits)
    if table_edits and table_part:
        parts[table_part] = _splice(table, table_edits)

    with zipfile.ZipFile(dst, "w") as book:
        book.comment = comment
        for member in members:
            book.writestr(member, parts[member.filename])
    return changed


def changed_cells(a: Path, b: Path, sheet: str) -> set[str]:
    """The cells of `sheet` whose values differ between workbooks `a` and `b`, as openpyxl reads them."""
    first, second = openpyxl.load_workbook(a, read_only=True), openpyxl.load_workbook(b, read_only=True)
    try:
        rows = zip_longest(first[sheet].iter_rows(values_only=True), second[sheet].iter_rows(values_only=True),
                           fillvalue=())
        return {f"{get_column_letter(column)}{row}"
                for row, (values_a, values_b) in enumerate(rows, start=1)
                for column, (x, y) in enumerate(zip_longest(values_a, values_b), start=1) if x != y}
    finally:
        first.close()
        second.close()
