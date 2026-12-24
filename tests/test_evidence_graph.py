"""The picture of an answer, read from a stand-in driver. Every record here is made up."""

from datetime import date

import pytest
from test_mcp_server import ReadDriver

from phmsa_kg.ids import case_iri, incident_iri, operator_iri, risk_iri, section_iri, violation_iri
from phmsa_kg.mcp_server import evidence_graph
from phmsa_kg.mcp_server.evidence_graph import ALLEGED, DIRECT, MAIN, QUESTION, SHOWN, EvidenceGraph, record_query
from phmsa_kg.mcp_server.graph_tools import BUILD, GraphTools

ACME, OTHER = operator_iri(7), operator_iri(8)
RISK, CASE, INCIDENT = risk_iri("risk-v0", date(2026, 8, 31), "hl", 7, "TX"), case_iri("1"), incident_iri("hl", "20190001")
RULE, LONE = section_iri("195.452"), section_iri("195.1")
BRIEF = {"question": "Which first?", "caveats": [], "ranking": [
    {"rank": 1, "operator": "7", "operator_name": "ACME PIPELINE CO", "reasons": [{"text": "x", "evidence": ["E1"]}],
     "rules_to_check": [{"section": "195.452", "why": "x", "evidence": ["E1"]}]}]}
LEDGER = [{"evidence_id": "E1", "tool": "explain_score", "arguments": {}, "build_id": "b", "retrieved_at": "t",
           "values": {"near": OTHER}, "sources": [ACME, RISK, INCIDENT, violation_iri("1", "195.452(c)"), LONE]}]
ROWS = {
    "Operator": [{"iri": ACME, "operator_id": 7, "name": "ACME PIPELINE CO"}, {"iri": OTHER, "operator_id": 8, "name": "OTHER LLC"}],
    "RiskAssessment": [{"iri": RISK, "score": 13.4265, "rank": 1, "sig_count": 6, "miles": 415.4, "state": "TX", "system": "hl",
                        "as_of": "2026-08-31"}],
    "Incident": [{"iri": INCIDENT, "date": "2019-08-29", "state": "TX", "system": "hl", "report_number": "20190001",
                  "significant": True, "fatalities": 0, "injuries": 1, "barrels": 1200.0, "material": "CARBON STEEL",
                  "installation_year": 1950}],
    "EnforcementCase": [{"iri": CASE, "cpf": "1", "case_type": "Warning Letter", "opened": "2020-01-02", "status": "closed",
                         "proposed_penalty": 1500000.0, "assessed_penalty": 0}],
    "Section": [{"iri": RULE, "number": "195.452", "title": "Integrity management.", "subpart_title": "Operation"},
                {"iri": LONE, "number": "195.1", "title": "Scope.", "subpart_title": "General"}],
}
LINKED = [{"source": RISK, "type": "ASSESSES", "target": ACME}, {"source": INCIDENT, "type": "REPORTED_BY", "target": ACME},
          {"source": CASE, "type": "AGAINST", "target": ACME}]


def drawn(result=BRIEF, ledger=LEDGER, rows=ROWS, links=LINKED, alleged=({"source": CASE, "target": RULE},)):
    driver = ReadDriver({**{record_query(label): found for label, found in rows.items()}, DIRECT: list(links),
                         ALLEGED: list(alleged), BUILD: [{"id": "b-test"}]})
    return EvidenceGraph(GraphTools(driver)).of(result, ledger), driver


def titled(graph):
    return {node["id"]: node for node in graph["nodes"]}


def test_the_records_come_from_the_evidence_the_result_cites():
    graph, driver = drawn()
    asked = driver.asked[0][1]["iris"]
    assert {ACME, OTHER, RISK, INCIDENT, CASE, RULE, LONE} == set(asked)  # a violation gives its case, a rule its section
    uncited, driver = drawn(ledger=[{**LEDGER[0], "evidence_id": "E9"}])
    assert set(driver.asked[0][1]["iris"]) == {ACME, RULE}  # what no claim cites is left out
    assert graph["build_id"] == "b-test" and uncited["nodes"]


def test_records_are_worded_for_reading():
    nodes = titled(drawn()[0])
    assert nodes[ACME]["title"] == "ACME PIPELINE CO" and nodes[ACME]["rank"] == 1 and "rank" not in nodes[OTHER]
    assert nodes[ACME]["facts"] == [["Operator ID", "7"]]
    assert nodes[RISK]["title"] == "Risk score 13.4" and ["Miles of pipe", "415.4"] in nodes[RISK]["facts"]
    facts = dict(nodes[INCIDENT]["facts"])
    assert nodes[INCIDENT]["title"] == "Aug 2019 incident" and facts["Date"] == "29 Aug 2019"
    assert facts["Barrels spilled"] == "1,200" and facts["Pipe installed"] == "1950" and facts["Deaths"] == "0"
    assert dict(nodes[CASE]["facts"])["Proposed penalty"] == "$1,500,000" and "Assessed penalty" not in dict(nodes[CASE]["facts"])
    assert nodes[RULE]["link"] == "https://www.ecfr.gov/current/title-49/section-195.452"


def test_a_case_is_linked_to_the_rule_it_alleges_was_broken():
    edges = drawn()[0]["edges"]
    says = next(edge["says"] for edge in edges if (edge["source"], edge["target"]) == (CASE, RULE))
    assert "alleges" in says


def test_everything_hangs_together_through_the_question():
    graph, _ = drawn()
    from_question = {edge["target"]: edge["says"] for edge in graph["edges"] if edge["source"] == QUESTION}
    assert from_question[ACME] == "ranked 1" and set(from_question) == {ACME, OTHER, LONE}  # one line to each loose group
    assert graph["nodes"][0]["id"] == QUESTION


def test_an_answer_that_ranks_rules_or_companies_numbers_them():
    answer = {"question": "q", "claims": [{"text": "x", "evidence": ["E1"]}],
              "result": {"kind": "ranking", "items": ["195.1", "other llc", "nothing here"], "value": None}}
    nodes = titled(drawn(answer)[0])
    assert nodes[LONE]["rank"] == 1 and nodes[OTHER]["rank"] == 2 and "rank" not in nodes[ACME]
    answer["result"]["kind"] = "list"
    assert not [node for node in drawn(answer)[0]["nodes"] if "rank" in node]


def big():
    cases = [case_iri(str(n)) for n in range(100, 180)]
    rows = {**ROWS, "EnforcementCase": [{"iri": iri, "cpf": iri[-3:], "opened": f"20{10 + n % 15}-01-01"}
                                        for n, iri in enumerate(cases)]}
    links = [LINKED[0], LINKED[1], *({"source": iri, "type": "AGAINST", "target": ACME} for iri in cases)]
    return drawn(rows=rows, links=links, alleged=[{"source": cases[3], "target": RULE}])[0], cases


def test_a_large_picture_starts_with_what_is_ranked_and_the_named_rules():
    graph, cases = big()
    main = {node["id"] for node in graph["nodes"] if node["main"]}
    assert {QUESTION, ACME, RISK, RULE, cases[3]} <= main  # the case that alleges the named rule comes before newer ones
    assert len(main) <= MAIN + 1 < len(graph["nodes"])


@pytest.mark.parametrize("only_main", [True, False])
def test_the_first_picture_and_the_whole_one_each_hang_together(only_main):
    graph, _ = big()
    ids = {node["id"] for node in graph["nodes"] if node["main"] or not only_main}
    reached, waiting = {QUESTION}, [QUESTION]
    while waiting:
        here = waiting.pop()
        for edge in graph["edges"]:
            ends = (edge["source"], edge["target"])
            if here in ends and set(ends) <= ids:
                fresh = set(ends) - reached
                reached |= fresh
                waiting += fresh
    assert reached == ids


def test_a_picture_with_no_records_is_empty():
    graph, _ = drawn(rows={}, links=[], alleged=[])
    assert graph["nodes"] == [] and graph["edges"] == []


def test_only_listed_kinds_and_properties_are_read():
    assert not {"NarrativeChunk", "Investigation", "AllegedViolation"} & set(SHOWN)
    names = {name for _, properties in SHOWN.values() for name in properties}
    assert not names & {"text", "ledger_json", "brief_json", "url", "source"}
    assert set(evidence_graph.LINKS) >= {"REPORTED_BY", "AGAINST", "ASSESSES", "REFERS_TO"}
