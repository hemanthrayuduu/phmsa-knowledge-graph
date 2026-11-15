import xml.etree.ElementTree as ET

import pytest

from phmsa_kg import config
from phmsa_kg.cfr.paragraphs import parse_paragraphs
from phmsa_kg.cfr.parse import parse_part
from phmsa_kg.ids import paragraph_iri
from phmsa_kg.ingest.enforcement import resolve_citation


def _div(*paragraphs):
    return ET.fromstring("<DIV8 N='192.999'><HEAD>§ 192.999 Test.</HEAD>" + "".join(f"<P>{p}</P>" for p in paragraphs)
                         + "</DIV8>")


def test_paragraph_levels_and_ambiguous_labels():
    paths = [p.path for p in parse_paragraphs(_div("(a) A", "(1) B", "(i) C", "(ii) D", "(2) E", "(h) F", "(i) G",
                                                   "(j) H"), "192.999")]
    assert paths == [("a",), ("a", "1"), ("a", "1", "i"), ("a", "1", "ii"), ("a", "2"), ("h",), ("i",), ("j",)]


def test_italic_levels():
    div = _div("(a) A", "(1) B", "(i) C", "(A) D", "(<I>1</I>) E", "(<I>i</I>) F")
    assert parse_paragraphs(div, "192.999")[-1].path == ("a", "1", "i", "A", "1", "i")


def test_a_heading_between_labels_and_unlabelled_text():
    div = _div("(b) <I>Heading.</I>—(1) <I>General.</I> One.", "(2) Two.")
    div.append(ET.fromstring("<FP>More of two.</FP>"))
    one, two = parse_paragraphs(div, "192.999")[1:]
    assert one.path == ("b", "1") and one.parent_iri == paragraph_iri("192.999", ["b"])
    assert two.text == "(2) Two. More of two."


def test_subparagraph_begins_after_parent_heading():
    div = _div("(h) <I>Head.</I> (1) One.", "(2) Two.", "(3) Three.",
                   "(4) <I>Special requirements</I>&#x2014;(i) <I>Immediate.</I> Text:", "(A) First.", "(B) Second.",
                   "(ii) <I>Sixty-day.</I> Text.", "(iii) Other.", "(5) Five.")
    made = {p.path: p for p in parse_paragraphs(div, "192.999")}
    for tail in ("i", "ii", "iii"):
        assert made[("h", "4", tail)].parent_iri == paragraph_iri("192.999", ["h", "4"])
    assert made[("h", "4", "i", "A")].parent_iri == paragraph_iri("192.999", ["h", "4", "i"])
    assert ("h", "5") in made and ("i",) not in made


@pytest.mark.data
def test_real_paragraphs(raw_dir):
    sections = {s.number: s for part in ("191", "192", "195") for s in parse_part(config.part_xml(part))}
    assert sum(s.part == 191 for s in sections.values()) == 14
    paragraphs = {p.iri: p for s in sections.values() for p in s.paragraphs}
    assert paragraphs[paragraph_iri("195.402", ["c", "3"])].parent_iri == paragraph_iri("195.402", ["c"])
    assert any(iri.endswith("/A-iii") for iri in paragraphs if "/195.12/" in iri)
    assert len(paragraphs) == sum(len(s.paragraphs) for s in sections.values())  # no two paragraphs share an IRI
    for tail in ("i", "ii", "iii", "iv"):
        assert paragraph_iri("195.452", ["h", "4", tail]) in paragraphs
    assert resolve_citation("195.452(h)(4)(i)", sections={"195.452"}, paragraphs=set(paragraphs)) == (
        "195.452", paragraph_iri("195.452", ["h", "4", "i"]), True)


def test_loose_citations():
    known = {paragraph_iri("195.452", ["h"]), paragraph_iri("195.452", ["h", "2"])}

    def cite(token):
        return resolve_citation(token, sections={"195.452"}, paragraphs=known)

    assert cite("195.452(h)(2)") == ("195.452", paragraph_iri("195.452", ["h", "2"]), True)
    assert cite("195.452(h)(2)(z)") == ("195.452", paragraph_iri("195.452", ["h", "2"]), False)
    assert cite("195.452 (h)") == cite("§195.452(h)") == ("195.452", paragraph_iri("195.452", ["h"]), True)
    assert cite("49 U.S.C. 60118") == cite("Part 192") == (None, None, False)


def test_duplicate_paragraph_iris_stop_the_build():
    from phmsa_kg.build import check_paragraph_iris
    from phmsa_kg.facts.models import Paragraph, Section
    from phmsa_kg.ids import section_iri

    def paragraph(label: str) -> Paragraph:
        return Paragraph(iri=paragraph_iri("195.1", ("a",)), section_number="195.1", path=("a",), label=label, text="x")

    section = Section(iri=section_iri("195.1"), number="195.1", part=195, title="t",
                      paragraphs=[paragraph("(a)"), paragraph("(a) again")])
    with pytest.raises(ValueError, match="195.1-a|195\\.1/a"):
        check_paragraph_iris([section])
    check_paragraph_iris([section.model_copy(update={"paragraphs": section.paragraphs[:1]})])
