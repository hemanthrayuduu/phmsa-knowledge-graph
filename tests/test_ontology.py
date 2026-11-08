from rdflib import RDF, Graph

from phmsa_kg import config
from phmsa_kg.facts.rdf import to_graph, write_graphs
from phmsa_kg.snapshot.verify import load_snapshot
from phmsa_kg.validate.gate import apply_rules


def test_ontology_declares_every_term_used(every_kind_of_fact, tmp_path):
    declared = set(Graph().parse(config.ONTOLOGY_FILE).subjects())
    graph = apply_rules(to_graph(every_kind_of_fact), config.RULES_FILE)
    files = write_graphs(graph, load_snapshot(), "b1", tmp_path)
    graph += Graph().parse(tmp_path / files["provenance"]["file"])  # and the build's own terms
    used = {t for s, p, o in graph for t in (p, o if p == RDF.type else None)
            if t is not None and str(t).startswith(config.ONT)}
    assert used - declared == set()
