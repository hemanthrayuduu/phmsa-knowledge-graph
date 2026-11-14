import json

import pytest

from phmsa_kg import config
from phmsa_kg.ask import QUESTION_GRAPHS, ask, ask_neo4j_cq3, latest_graph
from phmsa_kg.build import build_facts, build_slice
from phmsa_kg.facts.rdf import to_graph
from phmsa_kg.ids import incident_iri, operator_iri
from phmsa_kg.validate.gate import apply_rules, run_gate


@pytest.mark.data
def test_slice_answers(raw_dir, tmp_path):
    r = build_slice(build_dir=tmp_path, load_neo4j=False)
    assert r.counts["incidents"] == 803 and r.counts["cases"] == 146 and r.counts["alleged_violations"] == 452
    assert r.counts["mileage"] == 563 and not r.neo4j_loaded  # 554 liquid records, and Buckeye's 9 gas transmission ones
    assert r.counts["material_mileage"] == 73
    assert r.counts["quarantined"] == 0 and (r.out_dir / "quarantine.txt").read_text() == ""
    cq1 = ask("cq1", latest_graph(tmp_path, names=QUESTION_GRAPHS["cq1"]))
    assert len({row["number"] for row in cq1}) == 22
    pairs = [{k: row[k] for k in ("number", "refers_to")} for row in cq1]
    assert {"number": "195.573", "refers_to": "195.452"} in pairs
    assert {"number": "195.589", "refers_to": "195.579"} in pairs  # "§§ 195.569, 195.573(a) and (b), and 195.579(b)(3)"
    cq2 = ask("cq2", latest_graph(tmp_path, names=QUESTION_GRAPHS["cq2"]), incident="hl/20100181")
    assert cq2[0]["significant"] is True and cq2[0]["phmsa_flag"] is True
    assert {row["reason"] for row in cq2} == {"at least 50 barrels of another liquid",
                                              "cost of at least $50,000 in 1984 dollars"}
    rule = json.loads((r.out_dir / "significance.json").read_text())  # the analytics read the rule, not PHMSA's flag
    assert rule[incident_iri("hl", "20100181")] == sorted(row["reason"] for row in cq2)
    cq3 = ask("cq3", latest_graph(tmp_path, names=QUESTION_GRAPHS["cq3"]))
    assert (cq3[0]["number"], cq3[0]["count"]) == ("195.446", 4)


@pytest.mark.data
def test_build_without_neo4j(raw_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("NEO4J_PASSWORD", "wrong-password-on-purpose")
    r = build_slice(build_dir=tmp_path, load_neo4j=True)
    assert not r.neo4j_loaded and (r.out_dir / "graphs.json").exists()


@pytest.mark.data
@pytest.mark.neo4j
def test_cq3_same_in_neo4j(raw_dir, tmp_path, neo4j_driver):
    build_slice(build_dir=tmp_path, load_neo4j=True)
    cypher = [(r["number"], r["count"]) for r in ask_neo4j_cq3(neo4j_driver)]
    sparql = [(r["number"], r["count"]) for r in ask("cq3", latest_graph(tmp_path, names=QUESTION_GRAPHS["cq3"]))]
    assert cypher == sparql and cypher[0] == ("195.446", 4)  # every row, not just the first


@pytest.mark.data
def test_build_facts_includes_operators_without_incidents(raw_dir):
    facts = build_facts(raw_dir, [117])  # 12 cases and 8 mileage records, but no liquid incidents
    assert not facts.incidents and facts.cases and facts.mileage
    assert operator_iri(117) in {o.iri for o in facts.operators}
    run_gate(apply_rules(to_graph(facts), config.RULES_FILE), config.SHAPES_FILE)  # conforms: no exception
