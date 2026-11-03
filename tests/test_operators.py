"""Every operator gets one node, named from its latest filing, with its other names kept as aliases."""

from datetime import date

import pytest
import yaml
from conftest import hl_row, i_row, j_row, write_annual, write_incident_sheet
from rdflib import RDFS, SKOS, Literal, URIRef

from phmsa_kg import config
from phmsa_kg.build import build_facts
from phmsa_kg.facts.rdf import to_graph
from phmsa_kg.ids import operator_iri
from phmsa_kg.ingest.incidents import read_incidents
from phmsa_kg.ingest.mileage import read_decade_mileage
from phmsa_kg.ingest.operators import collect_operators
from phmsa_kg.load.neo4j_loader import to_rows

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())


def test_latest_name_wins_and_others_become_aliases():
    observations = [
        (31684, date(2010, 3, 1), "CONOCOPHILLIPS"),  # an incident
        (31684, date(2014, 1, 1), "Phillips 66 Pipeline LLC"),  # a case: the later name, in another case
        (31684, date(2015, 6, 2), "PHILLIPS 66 PIPELINE LLC"),  # an incident
    ]
    (op,) = collect_operators(observations, [31684])
    assert (op.iri, op.operator_id) == (operator_iri(31684), 31684)
    assert (op.name, op.aliases) == ("PHILLIPS 66 PIPELINE LLC", ["CONOCOPHILLIPS"])


def test_aliases_are_distinct_ignoring_case_and_whitespace_and_sorted():
    observations = [
        (7, date(2010, 1, 1), "zeta  pipe line"),
        (7, date(2011, 1, 1), "ALPHA PIPE LINE"),
        (7, date(2012, 1, 1), "Zeta Pipe Line"),  # the same name as the first, so one alias, in its later spelling
        (7, date(2013, 1, 1), "Acme Pipe  Line Co"),
        (7, date(2020, 1, 1), "ACME PIPE LINE CO "),  # the latest, written as the one before it, so not an alias
    ]
    (op,) = collect_operators(observations, [7])
    assert (op.name, op.aliases) == ("ACME PIPE LINE CO", ["ALPHA PIPE LINE", "Zeta Pipe Line"])


def test_blank_names_are_not_names():
    observations = [(1, date(2020, 1, 1), "A CO"), (1, date(2021, 1, 1), None), (1, date(2022, 1, 1), "  "),
                    (2, date(2020, 1, 1), None)]
    first, second = collect_operators(observations, [1, 2])
    assert (first.name, first.aliases) == ("A CO", [])
    assert (second.name, second.aliases) == (None, [])


def test_names_on_the_same_day_are_chosen_the_same_way_every_time():
    observations = [(1, date(2020, 1, 1), "SECOND CO"), (1, date(2020, 1, 1), "FIRST CO")]
    forward = collect_operators(observations, [1])
    backward = collect_operators(observations[::-1], [1])
    assert forward == backward
    assert {forward[0].name, *forward[0].aliases} == {"FIRST CO", "SECOND CO"} and len(forward[0].aliases) == 1


def test_every_referenced_operator_has_one_node():
    observations = [(1, date(2020, 1, 1), "A CO"), (1, date(2021, 1, 1), "A CO"), (4, date(2021, 1, 1), "D CO")]
    ops = collect_operators(observations, [3, 1, 2, 1])  # ID 1 is referenced twice, and 4 not at all
    assert [o.operator_id for o in ops] == [1, 2, 3]
    assert [o.iri for o in ops] == [operator_iri(1), operator_iri(2), operator_iri(3)]
    assert [o.name for o in ops] == ["A CO", None, None]  # no filing names 2 or 3: a node, with no name


def test_incident_names_are_recorded_with_the_incident_date(tmp_path):
    path = write_incident_sheet(tmp_path, "hl2010toPresent", [
        hl_row("20100001", NAME="CONOCOPHILLIPS", LOCAL_DATETIME="2010-03-01 08:00:00"),
        hl_row("20150001", NAME="PHILLIPS 66 PIPELINE LLC", LOCAL_DATETIME="2015-06-02 09:30:00"),
        hl_row("20150002", NAME="", LOCAL_DATETIME="2015-07-01 00:00:00"),  # no name: recorded as None
        hl_row("20150003", NAME="NEVER READ CO", LOCAL_DATETIME="2015-08-01 00:00:00", CAUSE="")])  # quarantined
    names: list = []
    read_incidents(path, "hl", [1], quarantine=[], names=names)
    assert names == [(1, date(2010, 3, 1), "CONOCOPHILLIPS"), (1, date(2015, 6, 2), "PHILLIPS 66 PIPELINE LLC"),
                     (1, date(2015, 7, 1), None)]


def test_annual_report_names_are_recorded_with_the_end_of_the_report_year(tmp_path):
    write_annual(tmp_path, 2020,
                 hl=[i_row(1, "Texas", PARTITOTAL=5, PARTA2NAMEOFCOMP="A PIPELINE CO"),
                     i_row(1, "Atlantis", PARTITOTAL=5, PARTA2NAMEOFCOMP="A PIPELINE CO"),  # no such state: still named
                     i_row(2, "Texas", PARTITOTAL=3, REPORT_NUMBER="B"),  # no name: recorded as None
                     i_row(4, "Texas", PARTITOTAL=2, REPORT_NUMBER="D", SUPPLEMENTAL_NUMBER=0,
                           PARTA2NAMEOFCOMP="MISSPELLED CO"),
                     i_row(4, "Texas", PARTITOTAL=2, REPORT_NUMBER="D", SUPPLEMENTAL_NUMBER=1,
                           PARTA2NAMEOFCOMP="CORRECTED CO")],  # the supplement replaces its report, and its name
                 gt=[j_row(3, "Texas", PARTJTTOTAL=4, PARTA2NAMEOFCOMP="C GAS CO")])
    names: list = []
    read_decade_mileage(years=range(2020, 2021), quarantine=[], dirs=(tmp_path, tmp_path), names=names)
    end = date(2020, 12, 31)
    assert sorted(names, key=lambda found: found[0]) == [
        (1, end, "A PIPELINE CO"), (1, end, "A PIPELINE CO"), (2, end, None), (3, end, "C GAS CO"),
        (4, end, "CORRECTED CO")]


def test_aliases_reach_the_graph_and_the_rows(tiny_facts):
    facts = tiny_facts.model_copy(deep=True)
    (operator,) = facts.operators
    operator.aliases = ["ENBRIDGE PIPELINES", "LAKEHEAD PIPE LINE COMPANY"]
    g = to_graph(facts)
    s = URIRef(operator.iri)
    assert set(g.objects(s, SKOS.altLabel)) == {Literal(alias) for alias in operator.aliases}
    assert set(g.objects(s, RDFS.label)) == {Literal(operator.name)}
    nodes, _ = to_rows(facts, {}, MAPPING)
    assert [(row["name"], row["aliases"]) for row in nodes["Operator"]] == [(operator.name, operator.aliases)]
    assert not list(to_graph(tiny_facts).objects(s, SKOS.altLabel))  # an operator with one name has no altLabel
    assert to_rows(tiny_facts, {}, MAPPING)[0]["Operator"][0]["aliases"] == []


@pytest.mark.data
def test_no_operator_without_a_name(raw_dir):
    facts = build_facts(raw_dir, None)
    assert len(facts.operators) == 2942 and len({o.operator_id for o in facts.operators}) == 2942
    assert [o.operator_id for o in facts.operators if not o.name] == []  # before, 1,915 had none
    assert sum(bool(o.aliases) for o in facts.operators) > 0
