"""49 CFR sections, their cross-references, and title-only stubs for sections in parts the graph doesn't load."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

from phmsa_kg.cfr.paragraphs import parse_paragraphs
from phmsa_kg.cfr.versions import amendment_dates
from phmsa_kg.facts.models import Section
from phmsa_kg.ids import section_iri

_SEC = r"\d{2,3}\.\d+[a-z]?(?:\([a-zA-Z0-9]+\))*"
# "§§ 195.402 and 195.404(a)", "§§ 192.3, 192.7 or § 192.9": a list after a double section sign
_LIST = re.compile(rf"§§\s*({_SEC}(?:(?:,\s*|\s+)(?:and\s+|or\s+|through\s+|to\s+)?(?:§\s*)?{_SEC})*)")
_ONE = re.compile(r"§\s*(\d{2,3}\.\d+[a-z]?)")
# A number in the pipeline safety parts (190 to 199) is a reference even without its own section sign:
# "§§ 195.573(a) and (b), and 195.579", "§ 195.50 and 195.52", "49 CFR 190.206", "Section 192.925", "under 195.402".
# One that follows a letter or digit is part of a name, as in "ASME B31.8".
_BARE = re.compile(r"(?<![\w.])(19\d\.\d+[a-z]?)")
_NUMBER = re.compile(r"\d{2,3}\.\d+[a-z]?")
_SKIP = {"HEAD", "CITA", "SOURCE", "AUTH", "EDNOTE"}


def _plain(element: ET.Element | None) -> str:
    return re.sub(r"\s+", " ", "".join(element.itertext())).strip() if element is not None else ""


def section_text(div: ET.Element) -> str:
    """The text of a section element: its paragraphs and tables, without the heading and the notes."""
    return " ".join(_plain(child) for child in div if child.tag not in _SKIP)


def section_refs(text: str, own: str) -> set[str]:
    """Section numbers a section's text refers to (paragraphs dropped, ranges not expanded)."""
    found: set[str] = set()
    for match in _LIST.finditer(text):
        found.update(_NUMBER.findall(match.group(1)))
    masked = _LIST.sub(lambda m: " " * len(m.group(0)), text)
    found.update(_ONE.findall(masked))
    found.update(_BARE.findall(text))
    found.discard(own)
    return found


def parse_part(xml_path: Path) -> list[Section]:
    """Live sections of one part, with their subpart and the sections they refer to."""
    sections: list[Section] = []

    def visit(element: ET.Element, letter: str | None, subpart_title: str | None, source: str = "") -> None:
        if element.tag in ("DIV5", "DIV6"):
            source += " " + _plain(element.find("SOURCE"))
        if element.tag == "DIV6":
            letter = element.get("N")
            head = _plain(element.find("HEAD"))
            subpart_title = head.split("—", 1)[1].strip() if "—" in head else head
        if element.tag == "DIV8":
            number = element.get("N") or ""
            head = _plain(element.find("HEAD"))
            if re.fullmatch(_NUMBER.pattern, number) and "[Reserved]" not in head:
                text = section_text(element)
                sections.append(Section(
                    iri=section_iri(number), number=number, part=int(number.split(".")[0]),
                    title=re.sub(rf"^§\s*{re.escape(number)}\s*", "", head), subpart=letter,
                    subpart_title=subpart_title, text=text, refers_to=sorted(section_refs(text, number)),
                    paragraphs=parse_paragraphs(element, number),
                    amended=amendment_dates(source + " " + _plain(element.find("CITA"))),
                    # "see the List of CFR Sections Affected": the notes list only some of the amendments
                    amendments_complete=not any("Sections Affected" in "".join(note.itertext())
                                                for note in element.iter("EDNOTE")),
                ))
            return
        for child in element:
            visit(child, letter, subpart_title, source)

    visit(ET.parse(xml_path).getroot(), None, None)
    return sections


def stub_sections(numbers: Iterable[str], toc_path: Path) -> list[Section]:
    """Number-and-title stubs from the eCFR outline, so citations to unloaded parts still link somewhere."""
    wanted = set(numbers)
    titles: dict[str, str] = {}

    def walk(node: dict) -> None:
        if node.get("type") == "section" and node.get("identifier") in wanted and not node.get("reserved"):
            titles[node["identifier"]] = (node.get("label_description") or "").strip()
        for child in node.get("children") or []:
            walk(child)

    walk(json.loads(Path(toc_path).read_text()))
    return [Section(iri=section_iri(n), number=n, part=int(n.split(".")[0]), title=t, stub=True)
            for n, t in sorted(titles.items())]


def section_texts(xml_path: Path) -> dict[str, str]:
    """The heading and text of every section in a file, by the number the file gives it: for one dated wording of a
    part. A reserved range such as `195.236-195.244` is keyed by its range."""
    return {div.get("N") or "": f"{_plain(div.find('HEAD'))} {section_text(div)}".strip()
            for div in ET.parse(xml_path).getroot().iter("DIV8")}
