"""Facts to RDF: the ontology's classes and properties, with SKOS for the cause and violation-category vocabularies.
A build writes the triples as named graphs, one per source, each with its PROV-O provenance."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from rdflib import OWL, RDF, RDFS, SKOS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.namespace import PROV

from phmsa_kg.config import BASE, GRAPH, ID, NARRATIVE_PROMPT, ONT, ONTOLOGY_FILE
from phmsa_kg.facts.models import FactSet
from phmsa_kg.facts.provenance import provenance
from phmsa_kg.ids import run_iri, scheme_iri, section_iri
from phmsa_kg.ingest.mileage import BUCKET_NAMES, MATERIAL_NAMES
from phmsa_kg.snapshot.verify import Snapshot, code_commit

KG = Namespace(ONT)
ONTOLOGY = BASE + "ontology"  # the ontology's own IRI

SOURCE_GRAPHS = ("phmsa-incidents", "phmsa-enforcement", "phmsa-annual-reports", "ecfr")  # named after their source
GRAPHS = (*SOURCE_GRAPHS, "ids", "vocabularies", "derived", "answer-key", "order-outcomes", "extraction", "ontology",
          "provenance")
# the mileage lives in Neo4j only; the answer key (PHMSA's significance flag) reaches neither store an agent can query
NOT_FOR_GRAPHDB = {"phmsa-annual-reports", "answer-key"}
_ROUTES = (  # (IRI prefix, graph): a subject goes in the graph of the first prefix it starts with
    (ID + "incident/", "phmsa-incidents"),
    (ID + "case/", "phmsa-enforcement"),  # a case's alleged violations too
    (ID + "mileage/", "phmsa-annual-reports"),  # by decade (with a state) and by material (without)
    (ID + "operator/", "ids"),
    (ID + "manufacturer/", "ids"),
    (ID + "cfr/", "ecfr"),  # a section, its paragraphs and its dated versions
    (ID + "term/", "ecfr"),  # a defined term, beside the section that defines it
    (ID + "cause/", "vocabularies"),
    (ID + "violation-category/", "vocabularies"),
    (ONTOLOGY, "ontology"),
    (ID + "build/", "provenance"),
    (ID + "snapshot/", "provenance"),
    (GRAPH, "provenance"),
)
_SCHEMES = {scheme_iri("cause"): "vocabularies", scheme_iri("violation-category"): "vocabularies",
            scheme_iri("defined-terms"): "ecfr"}
_DERIVED = {str(KG.significant), str(KG.significanceReason)}  # what the significance rules add to an incident
_ANSWER_KEY = str(KG.phmsaSignificantFlag)  # PHMSA's own label, kept in a graph of its own
# What a final order decided goes beside the allegation, in a graph of its own: the order, and an alleged violation's
# outcome with its source (the maintainer's hand labels, Decision 4)
_OUTCOMES = {str(KG.orderOutcome), str(KG.outcomeSource), str(KG.outcomeQuote), str(KG.outcomeWhere)}
ORDER_OUTCOMES_GRAPH = "hand-labels"  # `graph/order-outcomes/hand-labels`: who decided the outcomes
# What a model read in the narratives goes in a graph of its own, `graph/extraction/narrative-v1`, once the read-all
# decision is made (D40): the findings, and the cause category the model read beside the one PHMSA coded
_EXTRACTION = {str(KG.hasFinding), str(KG.readCauseCategory)}
AGENT = ID + "agent/claude-haiku-5-5"  # the model that reads the narratives


def type_iri(name: str) -> URIRef:
    """The SKOS concept of a finding type: `action_taken` is `kg:ActionTaken`."""
    return KG["".join(part.title() for part in name.split("_"))]


def graph_name(subject: str, predicate: str) -> str:
    """The named graph a triple goes in, chosen by its subject. What the significance rules add to an incident goes in
    `derived`, and PHMSA's own flag in `answer-key`. Raises ValueError for a subject no graph holds."""
    if subject in _SCHEMES:
        return _SCHEMES[subject]
    if predicate in _EXTRACTION or "/finding/" in subject or subject.startswith(ID + "run/") or subject == AGENT:
        return "extraction"
    if predicate in _OUTCOMES or (subject.startswith(ID + "case/") and subject.endswith("/order")):
        return "order-outcomes"
    for prefix, name in _ROUTES:
        if subject.startswith(prefix):
            if name == "phmsa-incidents":
                return "derived" if predicate in _DERIVED else "answer-key" if predicate == _ANSWER_KEY else name
            return name
    raise ValueError(f"No named graph holds {subject}")


def graph_iri(name: str, snapshot: Snapshot) -> str:
    """A named graph's IRI, which says what it was built from: a source's graph carries the date the source is as of,
    the IDs and the vocabularies the snapshot's tag, and the ontology its owl:versionInfo."""
    if name in SOURCE_GRAPHS:
        return f"{GRAPH}{name}/{snapshot.sources[name].as_of.isoformat()}"
    if name in ("ids", "vocabularies"):
        return f"{GRAPH}{name}/{snapshot.tag}"
    if name == "ontology":
        return f"{GRAPH}ontology/{Graph().parse(ONTOLOGY_FILE).value(URIRef(ONTOLOGY), OWL.versionInfo)}"
    if name == "derived":
        return f"{GRAPH}derived/significance-rules"
    if name == "answer-key":
        return f"{GRAPH}answer-key"
    if name == "order-outcomes":
        return f"{GRAPH}order-outcomes/{ORDER_OUTCOMES_GRAPH}"
    if name == "extraction":
        return f"{GRAPH}extraction/{NARRATIVE_PROMPT}"
    if name == "provenance":
        return f"{GRAPH}provenance"
    raise ValueError(f"No named graph is called {name!r}")


def write_graphs(graph: Graph, snapshot: Snapshot, build_id: str, out_dir: Path, commit: str | None = None,
                 started: datetime | None = None) -> dict[str, dict]:
    """Write each named graph to `out_dir/graphs/{name}.nt`: each triple of `graph` in the graph `graph_name` gives,
    the ontology file as `ontology`, and the build's provenance as `provenance` (with `commit`, read from git when not
    given). Also writes graphs.json, which it returns: each graph's IRI, file, triple count and whether GraphDB loads
    it."""
    parts = {name: Graph() for name in GRAPHS}
    for s, p, o in graph:
        parts[graph_name(str(s), str(p))].add((s, p, o))
    parts["ontology"] += Graph().parse(ONTOLOGY_FILE)
    iris = {name: graph_iri(name, snapshot) for name in GRAPHS}
    parts["provenance"] += provenance(snapshot, build_id, commit or code_commit(), iris, started)
    out_dir = Path(out_dir)
    (out_dir / "graphs").mkdir(parents=True, exist_ok=True)
    files: dict[str, dict] = {}
    for name, part in parts.items():
        file = f"graphs/{name}.nt"
        part.serialize(out_dir / file, format="nt", encoding="utf-8")
        files[name] = {"iri": iris[name], "file": file, "triples": len(part), "graphdb": name not in NOT_FOR_GRAPHDB}
    (out_dir / "graphs.json").write_text(json.dumps(files, indent=2))
    return files


def _decimal(value: float) -> Literal:
    return Literal(Decimal(repr(value)), datatype=XSD.decimal)


def _scheme(g: Graph, iri: str, label: str) -> URIRef:
    scheme = URIRef(iri)
    g.add((scheme, RDF.type, SKOS.ConceptScheme))
    g.add((scheme, SKOS.prefLabel, Literal(label, lang="en")))
    return scheme


def to_graph(facts: FactSet) -> Graph:
    g = Graph()
    g.bind("kg", KG)
    g.bind("id", Namespace(ID))
    g.bind("skos", SKOS)

    causes = _scheme(g, scheme_iri("cause"), "PHMSA incident causes")
    for c in facts.causes:
        s = URIRef(c.iri)
        g.add((s, RDF.type, SKOS.Concept))
        g.add((s, SKOS.prefLabel, Literal(c.label, lang="en")))
        g.add((s, SKOS.inScheme, causes))
        if c.broader_iri:
            g.add((s, SKOS.broader, URIRef(c.broader_iri)))
        else:
            g.add((s, SKOS.topConceptOf, causes))
            g.add((causes, SKOS.hasTopConcept, s))

    categories = _scheme(g, scheme_iri("violation-category"), "PHMSA violation categories")
    for category in facts.categories:
        s = URIRef(category.iri)
        g.add((s, RDF.type, SKOS.Concept))
        g.add((s, SKOS.prefLabel, Literal(category.label, lang="en")))
        g.add((s, SKOS.inScheme, categories))
        g.add((s, SKOS.topConceptOf, categories))
        g.add((categories, SKOS.hasTopConcept, s))

    for op in facts.operators:
        s = URIRef(op.iri)
        g.add((s, RDF.type, KG.Operator))
        if op.name:
            g.add((s, RDFS.label, Literal(op.name)))
        for alias in op.aliases:
            g.add((s, SKOS.altLabel, Literal(alias)))

    for manufacturer in facts.manufacturers:
        s = URIRef(manufacturer.iri)
        g.add((s, RDF.type, KG.Manufacturer))
        g.add((s, RDFS.label, Literal(manufacturer.name)))
        for spelling in manufacturer.spellings:
            g.add((s, KG.spelling, Literal(spelling)))

    for i in facts.incidents:
        s = URIRef(i.iri)
        g.add((s, RDF.type, KG.Incident))
        g.add((s, RDF.type, KG.HazardousLiquidIncident if i.file == "hl" else KG.GasIncident))
        g.add((s, RDFS.label, Literal(f"Incident {i.file}/{i.report_number}")))
        g.add((s, KG.system, Literal(i.system)))
        if i.gathering_type:
            g.add((s, KG.gatheringType, Literal(i.gathering_type)))
        g.add((s, KG.offshore, Literal(i.offshore)))
        if i.installation_year is not None:
            g.add((s, KG.installationYear, Literal(i.installation_year, datatype=XSD.integer)))
        if i.material:
            g.add((s, KG.pipeMaterial, Literal(i.material)))
        g.add((s, KG.reportedBy, URIRef(i.operator_iri)))
        g.add((s, KG.date, Literal(i.date, datatype=XSD.date)))
        if i.state:
            g.add((s, KG.state, Literal(i.state)))
        g.add((s, KG.onLinePipe, Literal(i.line_pipe)))
        g.add((s, KG.hasCause, URIRef(i.cause_iri)))
        g.add((s, KG.fatalities, Literal(i.fatalities, datatype=XSD.integer)))
        g.add((s, KG.injuries, Literal(i.injuries, datatype=XSD.integer)))
        g.add((s, KG.costIn1984Dollars, _decimal(i.cost_1984)))
        if i.barrels is not None:
            g.add((s, KG.barrelsReleased, _decimal(i.barrels)))
        g.add((s, KG.highlyVolatileLiquid, Literal(i.hvl)))
        g.add((s, KG.fire, Literal(i.fire)))
        g.add((s, KG.explosion, Literal(i.explosion)))
        g.add((s, KG.phmsaSignificantFlag, Literal(i.phmsa_significant_flag)))
        if i.mileage_unit_iri:
            g.add((s, KG.inMileageUnit, URIRef(i.mileage_unit_iri)))
        if i.manufacturer_iri:
            g.add((s, KG.manufacturedBy, URIRef(i.manufacturer_iri)))

    known_sections = {s.number for s in facts.sections}
    for sec in facts.sections:
        s = URIRef(sec.iri)
        g.add((s, RDF.type, KG.Section))
        g.add((s, RDFS.label, Literal(sec.title)))
        g.add((s, KG.sectionNumber, Literal(sec.number)))
        g.add((s, KG.part, Literal(sec.part, datatype=XSD.integer)))
        g.add((s, KG.stub, Literal(sec.stub)))
        if sec.subpart:
            g.add((s, KG.subpart, Literal(sec.subpart)))
        if sec.subpart_title:
            g.add((s, KG.subpartTitle, Literal(sec.subpart_title)))
        for number in sec.refers_to:
            if number in known_sections:
                g.add((s, KG.refersTo, URIRef(section_iri(number))))
        for day in sec.amended:
            g.add((s, KG.amendedOn, Literal(day, datatype=XSD.date)))
        if not sec.stub:  # a stub's amendment record is unknown, so nothing is said
            g.add((s, KG.amendmentsComplete, Literal(sec.amendments_complete)))
        for paragraph in sec.paragraphs:
            p = URIRef(paragraph.iri)
            g.add((p, RDF.type, KG.Paragraph))
            g.add((p, RDFS.label, Literal(paragraph.label)))
            g.add((p, KG.inSection, s))
            g.add((p, KG.paragraphPath, Literal("/".join(paragraph.path))))
            g.add((p, KG.text, Literal(paragraph.text)))
            if paragraph.parent_iri:
                g.add((p, KG.broaderParagraph, URIRef(paragraph.parent_iri)))

    defined = _scheme(g, scheme_iri("defined-terms"), "Terms the pipeline safety rules define")
    for term in facts.terms:
        t = URIRef(term.iri)
        g.add((t, RDF.type, SKOS.Concept))
        g.add((t, SKOS.prefLabel, Literal(term.label, lang="en")))
        g.add((t, SKOS.definition, Literal(term.definition, lang="en")))
        g.add((t, SKOS.inScheme, defined))
        g.add((t, SKOS.topConceptOf, defined))
        g.add((defined, SKOS.hasTopConcept, t))
        g.add((t, KG.definedIn, URIRef(section_iri(term.section_number))))
        g.add((t, KG.scopeKind, Literal(term.scope_kind)))
        g.add((t, KG.scopePart, Literal(term.scope_part, datatype=XSD.integer)))
        if term.scope_subpart:
            g.add((t, KG.scopeSubpart, Literal(term.scope_subpart)))

    for version in facts.versions:
        r = URIRef(version.iri)
        g.add((r, RDF.type, KG.SectionVersion))
        g.add((r, KG.versionOf, URIRef(section_iri(version.section_number))))
        g.add((r, KG.inForceFrom, Literal(version.in_force_from, datatype=XSD.date)))
        if version.in_force_until:
            g.add((r, KG.inForceUntil, Literal(version.in_force_until, datatype=XSD.date)))
        g.add((r, KG.substantive, Literal(version.substantive)))
        g.add((r, KG.removed, Literal(version.removed)))
        if version.text is not None:
            g.add((r, KG.text, Literal(version.text)))

    for case in facts.cases:
        s = URIRef(case.iri)
        g.add((s, RDF.type, KG.EnforcementCase))
        g.add((s, RDFS.label, Literal(f"Case {case.cpf}")))
        g.add((s, KG.againstOperator, URIRef(case.operator_iri)))
        g.add((s, KG.caseType, Literal(case.case_type)))
        g.add((s, KG.opened, Literal(case.opened, datatype=XSD.date)))
        if case.region:
            g.add((s, KG.region, Literal(case.region)))
        if case.status:
            g.add((s, KG.caseStatus, Literal(case.status)))
        if case.closed:
            g.add((s, KG.closed, Literal(case.closed, datatype=XSD.date)))
        if case.proposed_penalty is not None:
            g.add((s, KG.proposedPenalty, _decimal(case.proposed_penalty)))
        if case.assessed_penalty is not None:
            g.add((s, KG.assessedPenalty, _decimal(case.assessed_penalty)))
        if case.final_order:
            g.add((s, KG.finalOrderDate, Literal(case.final_order, datatype=XSD.date)))
        for incident in case.names:
            g.add((s, KG.names, URIRef(incident)))
        for v in case.violations:
            a = URIRef(v.iri)
            g.add((s, KG.alleges, a))
            g.add((a, RDF.type, KG.AllegedViolation))
            g.add((a, KG.citationAsWritten, Literal(v.citation)))
            if v.paragraph:
                g.add((a, KG.paragraph, Literal(v.paragraph)))
            if v.section_number in known_sections:
                g.add((a, KG.cites, URIRef(section_iri(v.section_number))))
            if v.paragraph_iri:
                g.add((a, KG.citesParagraph, URIRef(v.paragraph_iri)))
                g.add((a, KG.paragraphExact, Literal(v.paragraph_exact)))
            if v.version_iri:
                g.add((a, KG.inForceVersion, URIRef(v.version_iri)))
            if v.wording_may_differ:
                g.add((a, KG.wordingMayDiffer, Literal(True)))
            if v.category_iri:
                g.add((a, KG.inCategory, URIRef(v.category_iri)))

    for order in facts.final_orders:
        o = URIRef(order.iri)
        g.add((o, RDF.type, KG.FinalOrder))
        g.add((o, RDFS.label, Literal(f"Final order of case {order.cpf}")))
        g.add((o, KG.finalOrderOf, URIRef(order.case_iri)))
        g.add((o, KG.orderType, Literal(order.doc_type)))
        g.add((o, KG.orderDate, Literal(order.date, datatype=XSD.date)))
        g.add((o, KG.orderUrl, Literal(order.url)))
    for outcome in facts.order_outcomes:  # the allegation stays as it is: the outcome sits beside it
        a = URIRef(outcome.violation_iri)
        g.add((a, KG.orderOutcome, Literal(outcome.outcome)))
        g.add((a, KG.outcomeSource, URIRef(outcome.order_iri)))
        if outcome.quote:
            g.add((a, KG.outcomeQuote, Literal(outcome.quote)))
        if outcome.where:
            g.add((a, KG.outcomeWhere, Literal(outcome.where)))

    for read in facts.readings:  # the model's reading, beside the code PHMSA gave: it never replaces it
        g.add((URIRef(read.incident_iri), KG.readCauseCategory, Literal(read.category)))
    for found in facts.findings:
        f, activity, agent = URIRef(found.iri), URIRef(run_iri(found.run)), URIRef(AGENT)
        g.add((URIRef(found.incident_iri), KG.hasFinding, f))
        g.add((f, RDF.type, KG.Finding))
        g.add((f, KG.findingType, type_iri(found.type)))
        g.add((f, KG.quote, Literal(found.quote)))
        g.add((f, KG.start, Literal(found.start, datatype=XSD.integer)))
        g.add((f, KG.end, Literal(found.end, datatype=XSD.integer)))
        g.add((f, PROV.wasGeneratedBy, activity))
        g.add((activity, RDF.type, PROV.Activity))
        g.add((activity, PROV.wasAssociatedWith, agent))
        g.add((activity, KG.promptVersion, Literal(found.prompt_version)))
        g.add((agent, RDF.type, PROV.SoftwareAgent))
        g.add((agent, RDFS.label, Literal(f"{found.model}, reading the narratives")))

    for m in facts.mileage:
        s = URIRef(m.iri)
        g.add((s, RDF.type, KG.DecadeMileage))
        g.add((s, KG.system, Literal(m.system)))
        g.add((s, KG.forOperator, URIRef(m.operator_iri)))
        g.add((s, KG.year, Literal(m.year, datatype=XSD.integer)))
        g.add((s, KG.state, Literal(m.state)))
        g.add((s, KG.miles, _decimal(m.miles)))
        g.add((s, KG.onshoreMiles, _decimal(m.onshore_miles)))
        for decade, miles in m.by_decade.items():
            g.add((s, KG["onshoreMiles" + BUCKET_NAMES[decade]], _decimal(miles)))

    for mm in facts.material_mileage:
        s = URIRef(mm.iri)
        g.add((s, RDF.type, KG.MaterialMileage))
        g.add((s, KG.system, Literal(mm.system)))
        g.add((s, KG.materialMileageFor, URIRef(mm.operator_iri)))
        g.add((s, KG.year, Literal(mm.year, datatype=XSD.integer)))
        g.add((s, KG.miles, _decimal(mm.miles)))
        g.add((s, KG.onshoreMiles, _decimal(mm.onshore_miles)))
        for material, miles in mm.by_material.items():
            g.add((s, KG["onshoreMiles" + MATERIAL_NAMES[material]], _decimal(miles)))
    return g
