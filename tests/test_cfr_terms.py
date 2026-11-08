import xml.etree.ElementTree as ET
from collections import Counter

import pytest

from phmsa_kg.cfr.terms import all_terms, parse_terms
from phmsa_kg.facts.models import Section
from phmsa_kg.ids import section_iri, term_iri


def test_definitions_and_their_scope():
    div = ET.fromstring("<DIV8 N='192.999'><HEAD>§ 192.999 Definitions.</HEAD><P>As used in this subpart—</P>"
                        "<P><I>Abandoned</I> means removed from service.</P><P><I>Barrel</I> has the meaning in § 195.2.</P>"
                        "<P>(a) <I>General.</I> This paragraph means nothing special.</P></DIV8>")
    section = Section(iri=section_iri("192.999"), number="192.999", part=192, title="Definitions.", subpart="O")
    terms = parse_terms(div, section)
    assert [t.label for t in terms] == ["Abandoned", "Barrel"]
    assert {(t.scope_kind, t.scope_part, t.scope_subpart) for t in terms} == {("subpart", 192, "O")}


@pytest.mark.data
def test_real_terms(raw_dir):
    terms = all_terms()
    hca = sorted((t.iri, t.scope_kind) for t in terms if t.label.lower() == "high consequence area")
    assert hca == [(term_iri("192.903", "high consequence area"), "subpart"),
                   (term_iri("195.450", "high consequence area"), "section")]
    per_section = Counter(t.section_number for t in terms)
    assert per_section["195.2"] == 45 and per_section["192.3"] == 55
    assert {t.scope_kind for t in terms if t.section_number == "195.553"} == {"subpart"}
    assert per_section["191.3"] == 15
    assert len(terms) == 169 and len([t for t in terms if not t.section_number.startswith("191.")]) == 154
