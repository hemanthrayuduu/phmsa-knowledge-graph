"""Test 4: significance reasoning (spec 6.1, Decision 6 of plan 3).

Two definitions of "significant" are checked against PHMSA's flag, the answer key (which is allowed here, because this
test measures the definitions and no rule, feature or agent reads the flag): the SHACL-AF rule, whose result is in the
graph as `kg:significant`, and the OWL class `kg:SignificantIncident`. GraphDB's ruleset doesn't reason over datatype
restrictions, so the class is evaluated by a small evaluator in code over every incident, on the ontology's own text.

The evaluator is closed-world about the facts it reads (a property an incident doesn't have fails a restriction) and
knows exactly the constructs the class uses: named classes (by type, and by `rdfs:subClassOf` in the ontology),
`owl:intersectionOf`, `owl:unionOf`, `owl:someValuesFrom` over a datatype restricted by numeric facets, and
`owl:hasValue` (a literal). Supported means exactly the class's constructs: a datatype other than xsd:integer
or xsd:decimal, or a value that isn't a literal, is refused. Any other construct raises `UnsupportedConstruct`, so the check can't pass by skipping what it
doesn't understand.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from rdflib import OWL, RDF, RDFS, XSD, Graph, Literal, URIRef
from rdflib.collection import Collection
from rdflib.term import Node

from phmsa_kg import config

CLASS = URIRef(config.ONT + "SignificantIncident")
INCIDENT = URIRef(config.ONT + "Incident")
SIGNIFICANT = URIRef(config.ONT + "significant")
FLAG = URIRef(config.ONT + "phmsaSignificantFlag")
REPORT_FILE = config.ROOT / "docs" / "evaluation" / "test-4-significance.md"
_FACETS: dict[Node, Callable[[Decimal, Decimal], bool]] = {XSD.minInclusive: lambda v, c: v >= c, XSD.minExclusive: lambda v, c: v > c,
           XSD.maxInclusive: lambda v, c: v <= c, XSD.maxExclusive: lambda v, c: v < c}


_DATATYPES = {XSD.integer, XSD.decimal}  # the datatypes the class restricts


class UnsupportedConstruct(ValueError):
    """The class uses an OWL construct the evaluator doesn't know."""


def _items(ontology: Graph, head: Node | None) -> list[Node]:
    return [] if head is None else list(Collection(ontology, head))


def _number(value: Literal) -> Decimal:
    return Decimal(str(value.toPython()))


class Evaluator:
    def __init__(self, ontology: Graph, data: Graph):
        self.ontology, self.data = ontology, data
        self._subclasses: dict[Node, set[Node]] = {}

    def _types(self, subject: Node, cls: Node) -> bool:
        """Is `subject` of the named class: by type, or by a type that the ontology makes a subclass of it."""
        if cls not in self._subclasses:
            below, queue = {cls}, [cls]
            while queue:
                for child in self.ontology.subjects(RDFS.subClassOf, queue.pop()):
                    if child not in below:
                        below.add(child)
                        queue.append(child)
            self._subclasses[cls] = below
        return any(t in self._subclasses[cls] for t in self.data.objects(subject, RDF.type))

    def holds(self, subject: Node, expression: Node) -> bool:
        onto = self.ontology
        if isinstance(expression, URIRef):
            return self._types(subject, expression)
        if (expression, OWL.intersectionOf, None) in onto:
            return all(self.holds(subject, part) for part in _items(onto, onto.value(expression, OWL.intersectionOf)))
        if (expression, OWL.unionOf, None) in onto:
            return any(self.holds(subject, part) for part in _items(onto, onto.value(expression, OWL.unionOf)))
        if (expression, RDF.type, OWL.Restriction) in onto:
            return self._restriction(subject, expression)
        raise UnsupportedConstruct(f"a class expression that is none of the five constructs: {expression}")

    def _restriction(self, subject: Node, restriction: Node) -> bool:
        onto = self.ontology
        prop = onto.value(restriction, OWL.onProperty)
        if prop is None:
            raise UnsupportedConstruct("a restriction with no property")
        values = list(self.data.objects(subject, prop))
        if (restriction, OWL.hasValue, None) in onto:
            wanted = onto.value(restriction, OWL.hasValue)
            if not isinstance(wanted, Literal):
                raise UnsupportedConstruct(f"a hasValue that isn't a literal: {restriction}")
            return any(isinstance(v, Literal) and isinstance(wanted, Literal)
                       and v.toPython() == wanted.toPython() for v in values)
        if (restriction, OWL.someValuesFrom, None) in onto:
            filler = onto.value(restriction, OWL.someValuesFrom)
            if isinstance(filler, Literal) or filler is None or isinstance(filler, URIRef):
                raise UnsupportedConstruct(f"a someValuesFrom that isn't a restricted datatype: {restriction}")
            facets = self._facets(filler)
            return any(isinstance(v, Literal) and all(test(_number(v), bound) for test, bound in facets)
                       for v in values)
        raise UnsupportedConstruct(f"a restriction that is neither hasValue nor someValuesFrom: {restriction}")

    def _facets(self, datatype: Node | None) -> list[tuple]:
        onto = self.ontology
        if datatype is None or (datatype, OWL.withRestrictions, None) not in onto:
            raise UnsupportedConstruct("a someValuesFrom that isn't a datatype with restrictions")
        if onto.value(datatype, OWL.onDatatype) not in _DATATYPES:
            raise UnsupportedConstruct("an owl:onDatatype other than xsd:integer or xsd:decimal")
        facets = []
        for item in _items(onto, onto.value(datatype, OWL.withRestrictions)):
            for facet, bound in onto.predicate_objects(item):
                if facet not in _FACETS:
                    raise UnsupportedConstruct(f"a datatype facet the evaluator doesn't know: {facet}")
                facets.append((_FACETS[facet], _number(bound)))  # type: ignore[arg-type]
        return facets


def owl_members(ontology: Graph, data: Graph, cls: URIRef = CLASS) -> set[str]:
    """The incidents of `data` that belong to the OWL class `cls`, by evaluating the class's definition (its
    `owl:equivalentClass` expression) in `ontology`. Only incidents are tried."""
    definition = ontology.value(cls, OWL.equivalentClass)
    if definition is None:
        raise UnsupportedConstruct(f"{cls} has no equivalentClass definition")
    evaluator = Evaluator(ontology, data)
    return {str(s) for s in set(data.subjects(RDF.type, INCIDENT)) if evaluator.holds(s, definition)}


@dataclass(frozen=True)
class Comparison:
    total: int
    agree: int
    flagged_missed: int  # PHMSA flags it, the definition doesn't find it
    unflagged_found: int  # the definition finds it, PHMSA doesn't flag it


def compare(flag: dict[str, bool], found: Iterable[str]) -> Comparison:
    found = set(found)
    missed = sum(yes and iri not in found for iri, yes in flag.items())
    extra = sum(not yes and iri in found for iri, yes in flag.items())
    return Comparison(len(flag), len(flag) - missed - extra, missed, extra)


@dataclass(frozen=True)
class Test4Result:
    incidents: int
    flagged: int
    rule: Comparison
    owl: Comparison
    owl_vs_rule_differ: int


def run(graph: Graph) -> Test4Result:
    """Test 4 over a graph holding the ontology, `phmsa-incidents`, `derived` and `answer-key` of one build."""
    flag = {str(s): bool(o.toPython()) if isinstance(o, Literal) else False for s, o in graph.subject_objects(FLAG)}
    rule = {str(s) for s, o in graph.subject_objects(SIGNIFICANT) if isinstance(o, Literal) and o.toPython() is True}
    owl = owl_members(graph, graph)
    return Test4Result(len(flag), sum(flag.values()), compare(flag, rule), compare(flag, owl),
                       len(rule ^ owl))


def render(result: Test4Result, build: str) -> str:
    def row(name: str, c: Comparison) -> str:
        return (f"| {name} | {c.agree} of {c.total} | {100 * c.agree / c.total:.2f}% | {c.flagged_missed} | "
                f"{c.unflagged_found} |")

    return "\n".join([
        "# Test 4: significance reasoning", "",
        (f"Generated by `phmsa-kg eval test4` on build `{build}`. PHMSA's own flag (`SIGNIFICANT`) is the answer key, "
         "which is allowed here: this test measures the two definitions of significance in the project, and no rule, "
         "feature or agent reads the flag. Counts only."), "",
        "## What is compared", "",
        ("- **The SHACL-AF rule** (`shapes/significance.ttl`): the build writes `kg:significant` for an incident that "
         "meets a criterion, and the build gate refuses a build where it disagrees with the flag."),
        ("- **The OWL class `kg:SignificantIncident`** (`ontology/phmsa-kg.ttl`), the same definition in OWL 2 for a "
         "reasoner such as Protégé. GraphDB's `rdfsplus-optimized` ruleset doesn't reason over datatype "
         "restrictions, so a small evaluator in code (`phmsa_kg/evaluation/test4.py`) reads the class's own text "
         "(intersection, union, `someValuesFrom` with numeric facets, `hasValue`) and runs it over every incident. It "
         "raises on any other construct (a datatype other than xsd:integer or xsd:decimal, a non-literal value), so it "
         "supports exactly the constructs this class uses and can't pass by skipping what it doesn't understand. Facts an incident "
         "lacks fail a restriction (closed world), which is how the flag's own criteria treat a missing figure."), "",
        "## Agreement with PHMSA's flag", "",
        f"All {result.incidents} incidents of both PHMSA files; {result.flagged} carry the flag.", "",
        "| Definition | Agrees | Share | Flagged, not found | Found, not flagged |", "|---|---|---|---|---|",
        row("SHACL-AF rule", result.rule), row("OWL class, evaluated in code", result.owl), "",
        f"The OWL class and the rule differ on {result.owl_vs_rule_differ} incidents.", ""])


def write_report(path: Path, text: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text)
