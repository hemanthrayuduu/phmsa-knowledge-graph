"""PHMSA's significance flag is an answer key: no Neo4j node carries it, and GraphDB never receives it."""

import json

import pytest
import yaml
from rdflib import Graph, Literal, URIRef

from phmsa_kg import config
from phmsa_kg.ask import QUESTION_GRAPHS, ask, latest_graph
from phmsa_kg.facts.rdf import KG, graph_name, to_graph, write_graphs
from phmsa_kg.ids import incident_iri
from phmsa_kg.load.neo4j_loader import load, to_rows
from phmsa_kg.snapshot.verify import load_snapshot
from phmsa_kg.validate.gate import apply_rules

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())
FLAG = KG.phmsaSignificantFlag


def test_neo4j_rows_carry_no_answer_key(tiny_facts):
    nodes, _ = to_rows(tiny_facts, {}, MAPPING)
    assert nodes["Incident"] and not any("flag" in key for row in nodes["Incident"] for key in row)
    assert {row["iri"]: row["significant"] for row in nodes["Incident"]} == {i.iri: False for i in tiny_facts.incidents}


@pytest.mark.neo4j
def test_no_node_carries_the_answer_key(neo4j_driver, tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    with neo4j_driver.session() as session:
        found = session.run("MATCH (n) WHERE any(k IN keys(n) WHERE toLower(k) CONTAINS 'flag') RETURN count(n) AS n")
        assert found.single()["n"] == 0
        assert session.run("MATCH (i:Incident) RETURN count(i) AS n").single()["n"] == len(tiny_facts.incidents)


def _flag_graphs(out_dir) -> tuple[dict, dict[str, Graph]]:
    files = json.loads((out_dir / "graphs.json").read_text())
    return files, {name: Graph().parse(out_dir / info["file"], format="nt") for name, info in files.items()}


def test_the_answer_key_graph_is_not_for_graphdb(tiny_facts, tmp_path):
    flag = str(FLAG)
    assert graph_name(incident_iri("hl", "20100181"), flag) == "answer-key"
    assert graph_name(incident_iri("hl", "20100181"), str(KG.fatalities)) == "phmsa-incidents"
    files = write_graphs(apply_rules(to_graph(tiny_facts), config.RULES_FILE), load_snapshot(), "b1", tmp_path)
    assert files["answer-key"]["graphdb"] is False
    _, graphs = _flag_graphs(tmp_path)
    assert len(graphs["answer-key"]) == len(tiny_facts.incidents)
    assert {p for _, p, _ in graphs["answer-key"]} == {FLAG}
    for name, info in files.items():
        if info["graphdb"]:
            assert not list(graphs[name].triples((None, FLAG, None))), name
    assert (URIRef(incident_iri("hl", "20100181")), FLAG, Literal(True)) in graphs["answer-key"]


@pytest.mark.data
def test_no_graph_for_graphdb_holds_the_flag_in_a_real_build(everything):
    files, graphs = _flag_graphs(everything.out_dir)
    assert files["answer-key"]["graphdb"] is False and files["answer-key"]["triples"] > 0
    assert not any(list(graphs[name].triples((None, FLAG, None))) for name, info in files.items() if info["graphdb"])


def test_cq2_still_compares_with_the_answer_key(tiny_facts, tmp_path):
    write_graphs(apply_rules(to_graph(tiny_facts), config.RULES_FILE), load_snapshot(), "b1", tmp_path / "b1")
    (tmp_path / "latest.txt").write_text("b1")
    assert QUESTION_GRAPHS["cq2"] == ("phmsa-incidents", "derived", "answer-key")
    rows = ask("cq2", latest_graph(tmp_path, names=QUESTION_GRAPHS["cq2"]), incident="hl/20100181")
    assert rows and all(row["significant"] is True and row["phmsa_flag"] is True for row in rows)
    assert len({row["reason"] for row in rows}) == 2
    # without the answer key (what GraphDB holds) CQ2 still gives the rule's answer
    rows = ask("cq2", latest_graph(tmp_path, names=("phmsa-incidents", "derived")), incident="hl/20100181")
    assert rows and all(row["significant"] is True and row["phmsa_flag"] is None for row in rows)
