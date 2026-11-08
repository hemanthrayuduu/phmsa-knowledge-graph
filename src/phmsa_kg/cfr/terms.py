"""The terms a section defines, and the part, subpart or section each definition applies to."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

from phmsa_kg import config
from phmsa_kg.cfr.paragraphs import definition_of
from phmsa_kg.cfr.parse import parse_part
from phmsa_kg.facts.models import DefinedTerm, Section
from phmsa_kg.ids import term_iri

_SCOPE = re.compile(r"(?:As used in|For (?:the )?purposes of|apply to|In) this (part|subpart|section)")


def _plain(element: ET.Element) -> str:
    return re.sub(r"\s+", " ", "".join(element.itertext())).strip()


def parse_terms(div: ET.Element, section: Section) -> list[DefinedTerm]:
    """The definitions in a section: a paragraph that opens with an italic term and then `means`, `has the meaning`,
    `includes` or `is defined`. The scope is the first `this part`, `this subpart` or `this section` of the
    section's first two paragraphs, and the section itself when they name none."""
    paragraphs = [child for child in div if child.tag == "P"]
    scope = "section"
    for p in paragraphs[:2]:
        match = _SCOPE.search(_plain(p))
        if match:
            scope = match.group(1)
            break
    terms: dict[str, DefinedTerm] = {}
    for p in paragraphs:
        defined = definition_of(p)
        if defined is None:
            continue
        label = defined[0].rstrip(".")
        iri = term_iri(section.number, label)
        terms.setdefault(iri, DefinedTerm(
            iri=iri, label=label, section_number=section.number, definition=defined[1], scope_kind=scope,  # type: ignore[arg-type]
            scope_part=section.part, scope_subpart=section.subpart if scope == "subpart" else None))
    return list(terms.values())


def terms_in_part(xml_path: Path, sections: Iterable[Section]) -> list[DefinedTerm]:
    """Every term the sections of one part define. `sections` are the part's parsed sections."""
    by_number = {s.number: s for s in sections}
    return [term for div in ET.parse(xml_path).getroot().iter("DIV8") if div.get("N") in by_number
            for term in parse_terms(div, by_number[div.get("N") or ""])]


def all_terms() -> list[DefinedTerm]:
    """The terms of Parts 191, 192 and 195."""
    terms: list[DefinedTerm] = []
    for part in ("191", "192", "195"):
        path = config.part_xml(part)
        terms += terms_in_part(path, parse_part(path))
    return terms
