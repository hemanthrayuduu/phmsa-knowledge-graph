from datetime import date

import pytest

from phmsa_kg import config
from phmsa_kg.ids import category_iri, incident_iri
from phmsa_kg.ingest.enforcement import parse_citation, read_cases, split_list
from phmsa_kg.ingest.incidents import read_incidents


def test_parsing():
    assert split_list("Integrity Management,  Reporting") == ["Integrity Management", "Reporting"]
    assert parse_citation("195.452(h)(2)") == ("195.452", "(h)(2)")
    assert parse_citation("195.52") == ("195.52", None)


def test_unparseable_citation_kept():
    assert parse_citation("49 U.S.C. 60118") == (None, None)
    assert parse_citation("Part 195") == (None, None)


@pytest.mark.data
def test_read_slice_cases(raw_dir):
    incidents, _, _ = read_incidents(config.INCIDENT_FILE, config.SLICE_OPERATORS)
    cases, categories = read_cases(config.ENFORCEMENT_FILE, config.SLICE_OPERATORS, {i.iri for i in incidents})
    assert len(cases) == 146 and sum(len(c.violations) for c in cases) == 452
    assert category_iri("Integrity Management") in {cat.iri for cat in categories}
    c = next(c for c in cases if c.cpf == "320125013")
    assert c.opened == date(2012, 7, 5) and c.names == [incident_iri("hl", "20100181")] and len(c.violations) == 16
    by_cit = {v.citation: v for v in c.violations}
    assert by_cit["195.452(h)(2)"].category_iri == category_iri("Integrity Management")
    assert by_cit["195.52(a)"].category_iri == category_iri("Reporting")
    assert by_cit["195.505(c)"].category_iri == category_iri("Operator Qualification")
    assert by_cit["195.452(h)(2)"].section_number == "195.452" and by_cit["195.452(h)(2)"].paragraph == "(h)(2)"
