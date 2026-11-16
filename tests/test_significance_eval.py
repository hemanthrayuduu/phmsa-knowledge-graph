"""Test 4: the SHACL-AF rule's agreement with PHMSA's flag, and the OWL class `kg:SignificantIncident` evaluated in
code. Tiny facts here, the real graph in the one `data` test."""

import pytest
from rdflib import RDF, BNode, Graph, Literal, URIRef
from rdflib.namespace import XSD

from phmsa_kg import ask, config
from phmsa_kg.evaluation import test4

KG = config.ONT


def incident(graph, name, *, hl=True, fatalities=0, injuries=0, cost=0, barrels=None, hvl=False, fire=False,
             explosion=False):
    iri = URIRef(config.ID + "incident/" + name)
    graph.add((iri, RDF.type, URIRef(KG + "Incident")))
    if hl:
        graph.add((iri, RDF.type, URIRef(KG + "HazardousLiquidIncident")))
    graph.add((iri, URIRef(KG + "fatalities"), Literal(fatalities, datatype=XSD.integer)))
    graph.add((iri, URIRef(KG + "injuries"), Literal(injuries, datatype=XSD.integer)))
    graph.add((iri, URIRef(KG + "costIn1984Dollars"), Literal(str(cost), datatype=XSD.decimal)))
    graph.add((iri, URIRef(KG + "highlyVolatileLiquid"), Literal(hvl)))
    graph.add((iri, URIRef(KG + "fire"), Literal(fire)))
    graph.add((iri, URIRef(KG + "explosion"), Literal(explosion)))
    if barrels is not None:
        graph.add((iri, URIRef(KG + "barrelsReleased"), Literal(str(barrels), datatype=XSD.decimal)))
    return str(iri)


def ontology():
    graph = Graph()
    graph.parse(config.ROOT / "ontology" / "phmsa-kg.ttl", format="turtle")
    return graph


def test_the_owl_check_matches_the_rule_on_tiny_facts():
    data = Graph()
    expected = {
        incident(data, "none"): False,
        incident(data, "dead", fatalities=1): True,
        incident(data, "hurt", injuries=3): True,
        incident(data, "cost-edge", cost=50000): True,  # minInclusive
        incident(data, "cost-under", cost="49999.99"): False,
        incident(data, "hvl-5", barrels=5, hvl=True): True,
        incident(data, "hvl-under", barrels="4.9", hvl=True): False,
        incident(data, "liquid-50", barrels=50): True,
        incident(data, "liquid-under", barrels="49.9"): False,
        incident(data, "hvl-needs-5-not-50", barrels=20, hvl=True): True,
        incident(data, "fire", fire=True): True,
        incident(data, "explosion", explosion=True): True,
        incident(data, "gas-fire", hl=False, fire=True): False,  # fire counts only for a hazardous liquid incident
        incident(data, "gas-barrels", hl=False, barrels=80): False,
        incident(data, "gas-dead", hl=False, fatalities=2): True,
    }
    members = test4.owl_members(ontology(), data)
    assert {iri: iri in members for iri in expected} == expected


def test_the_evaluator_refuses_a_construct_it_does_not_know():
    onto = Graph()
    cls, bad = URIRef(KG + "X"), BNode()
    onto.add((cls, URIRef("http://www.w3.org/2002/07/owl#equivalentClass"), bad))
    onto.add((bad, RDF.type, URIRef("http://www.w3.org/2002/07/owl#Restriction")))
    data = Graph()
    incident(data, "one")
    with pytest.raises(test4.UnsupportedConstruct):
        test4.owl_members(onto, data, cls=cls)


def test_the_comparison_counts_each_kind_of_disagreement():
    flag = {"a": True, "b": True, "c": False, "d": False}
    result = test4.compare(flag, {"a", "c"})
    assert (result.total, result.agree, result.flagged_missed, result.unflagged_found) == (4, 2, 1, 1)


@pytest.mark.data
def test_owl_check_on_every_incident():
    try:
        graph = ask.latest_graph(names=["ontology", "phmsa-incidents", "derived", "answer-key"])
    except (FileNotFoundError, KeyError):
        pytest.skip("no full build in data/build")
    result = test4.run(graph)
    assert result.incidents == 8062
    assert result.rule.agree == 8062  # the SHACL-AF rule
    assert result.owl.agree == 8062  # the OWL class, evaluated in code, says what the rule says
    assert result.owl_vs_rule_differ == 0


OWL_NS = "http://www.w3.org/2002/07/owl#"


def _class_with(restriction_triples):
    onto, cls, node = Graph(), URIRef(KG + "X"), BNode()
    onto.add((cls, URIRef(OWL_NS + "equivalentClass"), node))
    onto.add((node, RDF.type, URIRef(OWL_NS + "Restriction")))
    onto.add((node, URIRef(OWL_NS + "onProperty"), URIRef(KG + "fatalities")))
    for p, o in restriction_triples(onto):
        onto.add((node, p, o))
    return onto, cls


def test_the_evaluator_refuses_hasvalue_and_somevaluesfrom_over_a_non_literal():
    data = Graph()
    incident(data, "one")
    for prop in ("hasValue", "someValuesFrom"):
        onto, cls = _class_with(lambda g, prop=prop: [(URIRef(OWL_NS + prop), URIRef(KG + "Thing"))])
        with pytest.raises(test4.UnsupportedConstruct):
            test4.owl_members(onto, data, cls=cls)


def test_the_evaluator_refuses_a_datatype_the_class_does_not_use():
    data = Graph()
    incident(data, "one")

    def triples(onto):
        dt, item = BNode(), BNode()
        onto.add((dt, URIRef(OWL_NS + "onDatatype"), XSD.double))
        onto.add((item, XSD.minExclusive, Literal(0)))
        from rdflib.collection import Collection
        head = BNode()
        Collection(onto, head, [item])
        onto.add((dt, URIRef(OWL_NS + "withRestrictions"), head))
        return [(URIRef(OWL_NS + "someValuesFrom"), dt)]

    onto, cls = _class_with(triples)
    with pytest.raises(test4.UnsupportedConstruct):
        test4.owl_members(onto, data, cls=cls)
