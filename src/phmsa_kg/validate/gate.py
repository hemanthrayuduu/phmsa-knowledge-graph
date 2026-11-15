"""The SHACL gate, and PHMSA's significance rule as SHACL-AF."""

from __future__ import annotations

import re
from pathlib import Path

from pyshacl import validate
from rdflib import OWL, RDF, RDFS, SH, Graph
from rdflib.paths import MulPath
from rdflib.term import Node

from phmsa_kg.facts.rdf import KG

_WHERE = re.compile(r"\bWHERE\s*\{", re.IGNORECASE)
_SUBQUERY = re.compile(r"\b(?:SELECT|(?:NOT\s+)?EXISTS|MINUS)\b", re.IGNORECASE)  # blocks the one-WHERE count can't see
_PREFIXES = SH.prefixes / MulPath(OWL.imports, "*") / SH.declare  # where SHACL finds a query's prefixes
_SHAPE_OPTIONS = (SH.targetNode, SH.targetSubjectsOf, SH.targetObjectsOf, SH.target, SH.order, SH.deactivated)
_RULE_OPTIONS = (SH.condition, SH.order, SH.deactivated)


class GateFailed(Exception):
    def __init__(self, report: str):
        super().__init__("The SHACL gate failed: the facts don't conform to the shapes.")
        self.report = report


def _refusals(rules: Graph, data: Graph, shape: Node, rule: Node) -> list[str]:
    """Why running `rule` once over the whole of `data` wouldn't give what pyshacl gives by running it once per focus
    node of `shape`. Empty when nothing stops it."""
    found = [f"{p.n3(rules.namespace_manager)} on {shape}" for p in _SHAPE_OPTIONS if (shape, p, None) in rules]
    found += [f"{p.n3(rules.namespace_manager)} on a rule of {shape}" for p in _RULE_OPTIONS if (rule, p, None) in rules]
    if (shape, RDF.type, RDFS.Class) in rules or (shape, RDF.type, OWL.Class) in rules:
        found.append(f"{shape} is a class, so its instances are targets too")
    if (rule, RDF.type, SH.SPARQLRule) not in rules:
        found.append(f"a rule of {shape} isn't a sh:SPARQLRule")
    if any(len(_WHERE.findall(str(query))) != 1 or _SUBQUERY.search(str(query))
           for query in rules.objects(rule, SH.construct)):
        found.append(f"a rule of {shape} has a subquery, or no WHERE")  # a subquery binds a ?this of its own
    found += [f"the data declares subclasses of {target}, which pyshacl would target too"
              for target in rules.objects(shape, SH.targetClass) if (None, RDFS.subClassOf, target) in data]
    return found


def apply_rules(data: Graph, rules_path: Path) -> Graph:
    """Add to `data` the triples the SHACL-AF rules infer, and return it.

    Each rule's CONSTRUCT runs once over the whole graph, with `$this` as the variable `?this`, which the WHERE clause
    binds to every instance of the shape's sh:targetClass. pyshacl's engine gives the same triples but runs the query
    once per instance, which takes minutes on the full graph. As there, a rule's triples are added before the next
    rule runs. A rule that can't be run this way raises NotImplementedError before anything is added: one with
    sh:condition, sh:order or sh:deactivated, a target other than sh:targetClass, or a subquery."""
    rules = Graph().parse(rules_path)
    queries: list[tuple[str, dict[str, str]]] = []
    for shape, rule in rules.subject_objects(SH.rule):
        refusals = _refusals(rules, data, shape, rule)
        if refusals:
            raise NotImplementedError("Can't run each rule once over the whole graph: " + "; ".join(refusals))
        prefixes = {str(rules.value(d, SH.prefix)): str(rules.value(d, SH.namespace))
                    for d in rules.objects(rule, _PREFIXES)}
        for construct in rules.objects(rule, SH.construct):
            query = str(construct).replace("$this", "?this")
            where = _WHERE.search(query)
            assert where is not None  # _refusals found exactly one
            for target in rules.objects(shape, SH.targetClass):
                queries.append((f"{query[:where.end()]} ?this a <{target}> . {query[where.end():]}", prefixes))
    for query, prefixes in queries:
        constructed = data.query(query, initNs=prefixes).graph
        assert constructed is not None  # a CONSTRUCT query's result is a graph
        data += constructed
    return data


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
