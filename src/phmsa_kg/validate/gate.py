"""The SHACL gate, and PHMSA's significance rule as SHACL-AF."""

from __future__ import annotations

from pathlib import Path

from pyshacl import shacl_rules, validate
from rdflib import Graph

from phmsa_kg.facts.rdf import KG


class GateFailed(Exception):
    def __init__(self, report: str):
        super().__init__("The SHACL gate failed: the facts don't conform to the shapes.")
        self.report = report


def apply_rules(data: Graph, rules_path: Path) -> Graph:
    """Return the data plus the triples the SHACL-AF rules infer."""
    rules = Graph().parse(rules_path)
    expanded = shacl_rules(data, shacl_graph=rules, advanced=True, inplace=False)
    assert isinstance(expanded, Graph)  # pyshacl returns text only when asked to serialize
    for prefix, namespace in data.namespaces():
        expanded.bind(prefix, namespace, replace=True)
    return expanded


def run_gate(data: Graph, shapes_path: Path) -> str:
    """Validate the facts. Returns the report text; raises GateFailed when anything doesn't conform."""
    shapes = Graph().parse(shapes_path)
    conforms, _, report = validate(data, shacl_graph=shapes, inference="none", advanced=False)
    if not conforms:
        raise GateFailed(report)
    return report


def significance(graph: Graph) -> dict[str, list[str]]:
    """Each significant incident's IRI, with its sorted reasons."""
    reasons: dict[str, list[str]] = {}
    for incident, reason in graph.subject_objects(KG.significanceReason):
        reasons.setdefault(str(incident), []).append(str(reason))
    return {iri: sorted(r) for iri, r in reasons.items()}
