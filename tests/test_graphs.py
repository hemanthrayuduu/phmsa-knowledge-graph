import json

import pytest
import yaml
from rdflib import RDF, RDFS, SKOS, Graph, Literal, URIRef
from rdflib.namespace import PROV

from phmsa_kg import config
from phmsa_kg.facts.rdf import KG, graph_name, to_graph, write_graphs
from phmsa_kg.ids import incident_iri, scheme_iri
from phmsa_kg.load.neo4j_loader import to_rows
from phmsa_kg.snapshot.verify import load_snapshot
from phmsa_kg.validate.gate import apply_rules


def test_every_triple_lands_in_exactly_one_graph(every_kind_of_fact, tmp_path):
    facts = every_kind_of_fact
    graph = apply_rules(to_graph(facts), config.RULES_FILE)
    files = write_graphs(graph, load_snapshot(), "b1", tmp_path)
    assert sum(v["triples"] for k, v in files.items() if k not in ("ontology", "provenance")) == len(graph)
    assert json.loads((tmp_path / "graphs.json").read_text()) == files
    graphs = {name: Graph().parse(tmp_path / info["file"]) for name, info in files.items()}
    assert (URIRef(incident_iri("hl", "20100181")), KG.significant, Literal(True)) in graphs["derived"]
    expected = {facts.operators[0].iri: "ids", facts.manufacturers[0].iri: "ids", facts.sections[0].iri: "ecfr",
                facts.mileage[0].iri: "phmsa-annual-reports", facts.material_mileage[0].iri: "phmsa-annual-reports",
                facts.categories[0].iri: "vocabularies",
                facts.sections[1].paragraphs[0].iri: "ecfr", facts.versions[0].iri: "ecfr", facts.terms[0].iri: "ecfr",
                scheme_iri("defined-terms"): "ecfr"}
    assert {iri: [name for name, g in graphs.items() if (URIRef(iri), None, None) in g] for iri in expected} == {
        iri: [name] for iri, name in expected.items()}  # Part 191's section, and both kinds of mileage
    violation = URIRef(facts.cases[0].violations[0].iri)  # the allegation stays in the enforcement graph, and its
    assert [name for name, g in graphs.items() if (violation, None, None) in g] == [  # outcome sits beside it
        "phmsa-enforcement", "order-outcomes"]
    assert (violation, KG.citationAsWritten, None) in graphs["phmsa-enforcement"]
    assert (violation, KG.orderOutcome, None) not in graphs["phmsa-enforcement"]
    assert (URIRef(facts.final_orders[0].iri), RDF.type, KG.FinalOrder) in graphs["order-outcomes"]
    assert (URIRef(facts.operators[0].iri), SKOS.altLabel, Literal("AN EARLIER NAME")) in graphs["ids"]
    assert files["phmsa-annual-reports"]["graphdb"] is False and files["ecfr"]["graphdb"] is True


def test_unknown_subjects_are_refused():
    with pytest.raises(ValueError):
        graph_name("http://example.org/thing", str(RDFS.label))


def test_each_graph_says_where_it_came_from(tiny_facts, tmp_path):
    snapshot = load_snapshot()
    files = write_graphs(to_graph(tiny_facts), snapshot, "b1", tmp_path)
    prov = Graph().parse(tmp_path / files["provenance"]["file"])
    for name, info in files.items():
        if name != "provenance":
            assert (URIRef(info["iri"]), PROV.wasGeneratedBy, URIRef(config.ID + "build/b1")) in prov
    incidents = snapshot.sources["phmsa-incidents"]
    source = URIRef(f"{config.ID}snapshot/{snapshot.tag}/phmsa-incidents")
    assert files["phmsa-incidents"]["iri"] == f"{config.GRAPH}phmsa-incidents/{incidents.as_of}"
    assert (URIRef(files["phmsa-incidents"]["iri"]), PROV.wasDerivedFrom, source) in prov
    assert (source, KG.asOf, Literal(incidents.as_of)) in prov
    assert files["ontology"]["iri"] == config.GRAPH + "ontology/0.2.0"


def test_each_neo4j_node_names_its_graph(every_kind_of_fact):
    from phmsa_kg.facts.chunks import narrative_chunks, rule_chunks

    facts = every_kind_of_fact
    chunks = narrative_chunks(facts.incidents[0].iri, "A made-up narrative.") + rule_chunks(facts)
    nodes, _ = to_rows(facts, {}, yaml.safe_load(config.MAPPING_FILE.read_text()), chunks)
    assert all(nodes.values())  # a node of every label
    # Chunks are in Neo4j only: their text isn't in the RDF graphs, so they have no graph of their own to name.
    assert [row["iri"] for label, rows in nodes.items() if not label.endswith("Chunk") for row in rows
            if row["source"] != graph_name(row["iri"], str(RDF.type))] == []


def test_write_graphs_refuses_an_unrouted_subject(tiny_facts, tmp_path):
    graph = to_graph(tiny_facts)
    graph.add((URIRef("http://example.org/thing"), RDFS.label, Literal("not ours")))
    with pytest.raises(ValueError, match="No named graph holds http://example.org/thing"):
        write_graphs(graph, load_snapshot(), "b1", tmp_path)
    assert not (tmp_path / "graphs.json").exists()  # nothing is written for a build that can't be routed
