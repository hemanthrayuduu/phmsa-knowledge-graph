import json
from datetime import date
from types import SimpleNamespace

import pytest
import yaml
from conftest import analytics_facts

from phmsa_kg import config
from phmsa_kg.agents.brief import BriefDraft, RankedUnit, Reason, RuleToCheck, check_citations
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.analytics.graph import operator_communities, similarities
from phmsa_kg.facts.models import AllegedViolation, Case, Section
from phmsa_kg.ids import case_iri, community_iri, incident_iri, operator_iri, risk_iri, section_iri, violation_iri
from phmsa_kg.load.neo4j_loader import load, save_assessments, save_communities, save_similarities, to_rows
from phmsa_kg.mcp_server.evidence import evidence
from phmsa_kg.mcp_server.graph_tools import COMMUNITY, COMMUNITY_MEMBERS, LOOKALIKES, GraphTools

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())


class EmptyDriver:
    """A driver whose every query returns no rows, as when the graph holds nothing that was asked for."""

    def session(self, **settings):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute_read(self, work):
        return work(self)

    def run(self, *args, **kwargs):
        return SimpleNamespace(data=list)


class StubDriver(EmptyDriver):
    """A driver that answers each query with the rows given for it (no rows for any other) and keeps what it was asked."""

    def __init__(self, rows: dict[str, list[dict]]):
        self.rows = rows
        self.asked: list[tuple[str, dict]] = []

    def run(self, query, *args, **kwargs):
        self.asked.append((query, kwargs))
        return SimpleNamespace(data=lambda: self.rows.get(query, []))


def test_an_unknown_section_is_not_found_and_backs_no_rule():
    tools = GraphTools(EmptyDriver())

    item = tools.section_text("195.999(b)")

    assert item.values == {"found": False}  # the number asked for stays in the arguments only
    assert item.arguments == {"section": "195.999"} and item.sources == []
    ledger = EvidenceLedger("test-build")
    recorded = ledger.record(item)
    unit = RankedUnit(rank=1, operator="1", operator_name="A CO", reasons=[],
                      rules_to_check=[RuleToCheck(section="195.999", why="the operator must comply",
                                                  evidence=[recorded.evidence_id])])
    ledger.record(evidence("rank_operators", {}, {"units": [{"rank": 1, "operator_id": 1, "operator": "A CO"}]}, [],
                           "unknown"))
    failures = check_citations(BriefDraft(question="q", ranking=[unit], caveats=[]), ledger)
    assert len(failures) == 1 and "rank 1 rule 1" in failures[0] and "195.999" in failures[0]


@pytest.mark.neo4j
def test_tools_return_evidence(neo4j_driver, tiny_facts):
    marshall = incident_iri("hl", "20100181")
    title = "Pipeline integrity management in high consequence areas"
    facts = tiny_facts.model_copy(deep=True)
    facts.sections.append(Section(iri=section_iri("195.452"), number="195.452", part=195, title=title, subpart="F",
                                  subpart_title="Subpart F - Operation and Maintenance", text="Each operator must..."))
    facts.cases.append(Case(
        iri=case_iri("32011001"), cpf="32011001", operator_iri=operator_iri(11169),
        case_type="Notice of Probable Violation", opened=date(2011, 3, 1), proposed_penalty=1000.0, names=[marshall],
        violations=[AllegedViolation(iri=violation_iri("32011001", "195.452(b)"), case_iri=case_iri("32011001"),
                                     citation="195.452(b)", section_number="195.452", paragraph="(b)",
                                     category_iri=None)]))
    nodes, rels = to_rows(facts, {marshall: ["cost of at least $50,000 in 1984 dollars"]}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    tools = GraphTools(neo4j_driver)

    profile = tools.operator_profile(11169, "MI", "hl")
    assert marshall in profile.sources
    assert "phmsa_significant_flag" not in json.dumps(profile.values)
    section = tools.section_text("195.452").values
    assert section["found"] is True and section["title"] == title
    assert tools.section_text("195.999").values == {"found": False}
    assert tools.assessment_count("MI", "hl") == 0  # nothing has been ranked in this database
    save_assessments(neo4j_driver, [{
        "iri": risk_iri("risk-test", date(2026, 8, 31), "hl", 11169, "MI"), "operator": operator_iri(11169),
        "system": "hl", "state": "MI", "operator_id": 11169, "as_of": date(2026, 8, 31), "rank": 1, "score": 3.5,
        "top_factors": ["shrunk_sig_rate"], "model_version": "risk-test", "miles": 500.0, "sig_count": 2,
        "sig_rate": 0.4, "enforcement_rate": 0.0}])
    assert tools.assessment_count("mi", "HL") == 1 and tools.assessment_count("MI", "gt") == 0
    top = tools.rank_operators("MI", "hl").values["units"]
    assert [(unit["rank"], unit["operator_id"]) for unit in top] == [(1, 11169)]


def test_operator_community_reads_the_saved_community():
    community = community_iri("hl", date(2026, 8, 31), 3)
    members = [{"iri": operator_iri(number), "name": f"OPERATOR {number}"} for number in (7, 8)]
    driver = StubDriver({COMMUNITY: [{"iri": community, "as_of": "2026-08-31", "size": 12,
                                      "top_causes": ["CORROSION FAILURE", "MATERIAL FAILURE OF PIPE OR WELD"],
                                      "top_shares": [0.5, 0.125]}],
                         COMMUNITY_MEMBERS: members})
    tools = GraphTools(driver)

    item = tools.operator_community(7, "HL")

    assert item.values == {
        "found": True, "operator_id": 7, "system": "hl", "as_of": "2026-08-31", "community": 3, "size": 12,
        "top_causes": [{"cause": "CORROSION FAILURE", "share": 0.5, "share_percent": 50},
                       {"cause": "MATERIAL FAILURE OF PIPE OR WELD", "share": 0.125, "share_percent": 13}],
        "members": ["OPERATOR 7", "OPERATOR 8"]}
    assert item.arguments == {"operator_id": 7, "system": "hl", "as_of": "2026-08-31"} and item.tool == "operator_community"
    assert item.sources == [community, operator_iri(7), operator_iri(8)]
    assert "phmsa_significant_flag" not in item.model_dump_json()
    assert [kwargs["rows"] for query, kwargs in driver.asked if query == COMMUNITY_MEMBERS] == [10]

    # a brief that says "13%" (12.5 rounded half up) or "50%" passes the citation check's number rule
    ledger = EvidenceLedger("test-build")
    ledger.record(evidence("rank_operators", {}, {"units": [{"rank": 1, "operator_id": 7, "operator": "OPERATOR 7"}]},
                           [], "test-build"))
    cited = ledger.record(item)
    reasons = [Reason(text=f"{percent}% of the community's incidents have that cause", evidence=[cited.evidence_id])
               for percent in (13, 50)]
    unit = RankedUnit(rank=1, operator="7", operator_name="OPERATOR 7", reasons=reasons, rules_to_check=[])
    assert check_citations(BriefDraft(question="q", ranking=[unit], caveats=[]), ledger) == []


def test_an_operator_with_no_saved_community_is_not_found():
    tools = GraphTools(EmptyDriver())

    item = tools.operator_community(7, "gt")

    assert item.values == {"found": False, "saved_dates": []} and item.sources == []
    assert item.arguments == {"operator_id": 7, "system": "gt", "as_of": "2026-08-31"}


def test_similar_operators_read_the_saved_look_alikes():
    rows = [{"iri": operator_iri(number), "as_of": "2026-08-31", "operator_id": number, "name": f"OPERATOR {number}",
             "similarity": similarity} for number, similarity in ((8, 0.97), (9, 0.5))]
    driver = StubDriver({LOOKALIKES: rows})
    tools = GraphTools(driver)

    item = tools.similar_operators(7, k=500)

    assert item.values == {"found": True, "operator_id": 7, "as_of": "2026-08-31", "similar": [
        {"rank": 1, "operator_id": 8, "name": "OPERATOR 8", "similarity": 0.97},
        {"rank": 2, "operator_id": 9, "name": "OPERATOR 9", "similarity": 0.5}]}
    assert item.arguments == {"operator_id": 7, "k": 50, "as_of": "2026-08-31"}  # at most 50 rows
    assert item.sources == [operator_iri(7), operator_iri(8), operator_iri(9)]
    assert "phmsa_significant_flag" not in item.model_dump_json()
    assert driver.asked[0][1]["k"] == 50


def test_an_operator_with_no_saved_look_alikes_is_not_found():
    tools = GraphTools(EmptyDriver())

    item = tools.similar_operators(7)

    assert item.values == {"found": False, "saved_dates": []} and item.sources == []
    assert item.arguments == {"operator_id": 7, "k": 5, "as_of": "2026-08-31"}


@pytest.mark.neo4j
def test_tools_read_saved_communities_and_look_alikes(neo4j_driver):
    nodes, rels = to_rows(analytics_facts(enforcement=True), {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    latest, earlier = date(2021, 12, 31), date(2020, 12, 31)
    communities = operator_communities(neo4j_driver, "hl", latest)
    save_communities(neo4j_driver, communities, "hl", latest)
    # an earlier set that groups them differently, and a later one for the other system: neither may be read
    save_communities(neo4j_driver, [{"community": 1, "size": 4, "members": [101, 102, 103, 201],
                                     "top_causes": [{"cause": "CORROSION FAILURE", "share": 0.75}]}], "hl", earlier)
    save_communities(neo4j_driver, communities, "gt", date(2023, 12, 31))
    save_similarities(neo4j_driver, similarities(neo4j_driver, latest, k=2), latest)
    save_similarities(neo4j_driver, {101: [{"operator_id": 201, "similarity": 0.5}]}, earlier)
    tools = GraphTools(neo4j_driver)

    community = tools.operator_community(201, "hl")
    assert community.values == {
        "found": True, "operator_id": 201, "system": "hl", "as_of": "2021-12-31", "community": 2, "size": 3,
        "top_causes": [{"cause": "EXCAVATION DAMAGE", "share": 1.0, "share_percent": 100}],
        "members": ["OPERATOR 201", "OPERATOR 202", "OPERATOR 203"]}
    assert community.sources == [community_iri("hl", latest, 2)] + [operator_iri(n) for n in (201, 202, 203)]
    unclustered = tools.operator_community(301, "hl").values  # too few incidents to be in a community
    assert (unclustered["found"], unclustered["in_community"], unclustered["operator"], unclustered["as_of"]) == (
        False, False, "OPERATOR 301", "2021-12-31")
    nothing_saved = tools.operator_community(301, "hl", as_of=date(2019, 1, 1)).values
    assert nothing_saved == {"found": False, "saved_dates": ["2020-12-31", "2021-12-31"]}

    similar = tools.similar_operators(101, k=2).values
    assert (similar["found"], similar["as_of"]) == (True, "2021-12-31")
    assert [(row["rank"], row["operator_id"], row["name"]) for row in similar["similar"]] == [
        (1, 102, "OPERATOR 102"), (2, 103, "OPERATOR 103")]
    assert [row["similarity"] for row in similar["similar"]] == pytest.approx([1.0, 1.0])
    assert [row["rank"] for row in tools.similar_operators(101, k=1).values["similar"]] == [1]
    assert tools.similar_operators(999).values["found"] is False


@pytest.mark.neo4j
def test_a_saved_community_whose_members_are_gone_lists_no_members(neo4j_driver):
    # a community can outlive its members' links, e.g. saved with IDs the graph no longer holds
    nodes, rels = to_rows(analytics_facts(enforcement=True), {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    as_of = date(2021, 12, 31)
    save_communities(neo4j_driver, [{"community": 1, "size": 2, "members": [998, 999],
                                     "top_causes": [{"cause": "CORROSION FAILURE", "share": 1.0}]}], "hl", as_of)

    item = GraphTools(neo4j_driver).operator_communities("hl")
    assert [c["members"] for c in item.values["communities"]] == [[]]
    assert item.sources == [community_iri("hl", as_of, 1)]


@pytest.mark.neo4j
def test_cited_sections_takes_any_cause_and_counts_each_case_once_across_systems(neo4j_driver):
    from conftest import analytics_incident

    from phmsa_kg.facts.models import Cause, FactSet, Operator
    from phmsa_kg.ids import cause_iri

    external, internal = ("CORROSION FAILURE", "EXTERNAL CORROSION"), ("CORROSION FAILURE", "INTERNAL CORROSION")
    hl, gt, inner = (analytics_incident("1", 101, external, date(2019, 3, 1), "hl"),
                     analytics_incident("2", 101, external, date(2019, 4, 1), "gt"),
                     analytics_incident("3", 101, internal, date(2019, 5, 1), "hl"))

    def case(cpf, names, number):
        return Case(iri=case_iri(cpf), cpf=cpf, operator_iri=operator_iri(101), case_type="Notice of Probable Violation",
                    opened=date(2020, 2, 3), names=[i.iri for i in names],
                    violations=[AllegedViolation(iri=violation_iri(cpf, number), case_iri=case_iri(cpf), citation=number,
                                                 section_number=number, paragraph=None, category_iri=None)])

    causes = [Cause(iri=cause_iri("CORROSION FAILURE"), label="CORROSION FAILURE"),
              Cause(iri=cause_iri(*external), label="EXTERNAL CORROSION", broader_iri=cause_iri("CORROSION FAILURE")),
              Cause(iri=cause_iri(*internal), label="INTERNAL CORROSION", broader_iri=cause_iri("CORROSION FAILURE"))]
    for parent in ("EQUIPMENT FAILURE", "OTHER INCIDENT CAUSE"):  # one sub-cause name under two parents
        causes += [Cause(iri=cause_iri(parent), label=parent),
                   Cause(iri=cause_iri(parent, "MISCELLANEOUS"), label="MISCELLANEOUS", broader_iri=cause_iri(parent))]
    facts = FactSet(operators=[Operator(iri=operator_iri(101), operator_id=101, name="OPERATOR 101")], causes=causes,
                    incidents=[hl, gt, inner],
                    sections=[Section(iri=section_iri(n), number=n, part=195, title=f"Section {n}")
                              for n in ("195.452", "195.402")],
                    cases=[case("1-2020-0001", [hl, gt], "195.452"), case("1-2020-0002", [inner], "195.402")])
    nodes, rels = to_rows(facts, {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    tools = GraphTools(neo4j_driver)

    def cited(cause, system=None):
        return {s["number"]: s["citations"] for s in tools.cited_sections(cause, system).values["sections"]}

    assert cited("EXTERNAL CORROSION") == {"195.452": 1}  # a sub-cause; the case naming both systems counts once
    assert cited("external corrosion (under Corrosion Failure)") == {"195.452": 1}  # the questions' own wording
    assert cited("CORROSION FAILURE") == {"195.452": 1, "195.402": 1}  # a category takes in its sub-causes
    assert cited("EXTERNAL CORROSION", "gt") == {"195.452": 1} and cited("INTERNAL CORROSION", "gt") == {}
    unclear = tools.cited_sections("MISCELLANEOUS", None).values
    assert unclear["sections"] == [] and unclear["ambiguous"] == ["MISCELLANEOUS (under EQUIPMENT FAILURE)",
                                                                  "MISCELLANEOUS (under OTHER INCIDENT CAUSE)"]
    assert cited("MISCELLANEOUS (under EQUIPMENT FAILURE)") == {}
    assert tools.cited_sections("NO SUCH CAUSE", None).values["found"] is False
