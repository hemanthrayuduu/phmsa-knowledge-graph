from collections import Counter
from datetime import date

import pytest
from conftest import case_row, write_cases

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
    incidents, _, _ = read_incidents(config.INCIDENT_FILES["hl"][0], "hl", config.SLICE_OPERATORS)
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


def test_case_reader_skips_blank_cells(tmp_path):
    path = write_cases(tmp_path, [case_row("1001"),
                                  case_row("1002", Operator_ID=""),  # blank operator
                                  case_row("1003", Opened_Date="")])  # blank opened date
    quarantine: list[str] = []
    cases, _ = read_cases(path, [1], set(), quarantine=quarantine)
    assert [c.cpf for c in cases] == ["1001"]
    assert len(quarantine) == 1 and "1003" in quarantine[0]


def test_case_fields(tmp_path):
    path = write_cases(tmp_path, [case_row("12345", Operator_ID="15007",
                                           Report_Number="Gas Transmission and Gathering - 20100070, LNG - 20200001",
                                           Case_Status="CLOSED", Closed_Date="3/2/12", Proposed_Penalties="1,234.50",
                                           Final_Order_Date="1/5/12", Region="Western")])
    (case,), _ = read_cases(path, None, {incident_iri("gt", "20100070")})
    assert case.names == [incident_iri("gt", "20100070")]
    assert (case.status, case.closed, case.proposed_penalty, case.final_order, case.region) == \
        ("closed", date(2012, 3, 2), 1234.5, date(2012, 1, 5), "Western")


@pytest.mark.data
def test_read_every_case(raw_dir):
    iris = {i.iri for f in ("hl", "gt") for i in read_incidents(config.INCIDENT_FILES[f][0], f)[0]}
    cases, _ = read_cases(config.ENFORCEMENT_FILE, None, iris)
    assert len(cases) == 5089 and sum(len(c.violations) for c in cases) == 17852
    links = [(c.iri, i) for c in cases for i in c.names]
    assert (len(links), len({i for _, i in links})) == (290, 257)
    assert Counter(c.region for c in cases) == {"Western": 1319, "Southwest": 1171, "Eastern": 1055, "Central": 965,
                                                "Southern": 527, "Headquarters": 52}
    assert Counter(c.status for c in cases) == {"closed": 4964, "open": 125}
    assert round(sum(c.proposed_penalty or 0 for c in cases)) == 151502570
    assert round(sum(c.assessed_penalty or 0 for c in cases)) == 102416074
