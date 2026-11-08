"""Facts to RDF: the ontology's classes and properties, with SKOS for the cause and violation-category vocabularies."""

from __future__ import annotations

from decimal import Decimal

from rdflib import RDF, RDFS, SKOS, XSD, Graph, Literal, Namespace, URIRef

from phmsa_kg.config import ID, ONT
from phmsa_kg.facts.models import FactSet
from phmsa_kg.ids import scheme_iri, section_iri
from phmsa_kg.ingest.mileage import BUCKET_NAMES, MATERIAL_NAMES

KG = Namespace(ONT)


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
            if v.category_iri:
                g.add((a, KG.inCategory, URIRef(v.category_iri)))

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

    for m in facts.material_mileage:
        s = URIRef(m.iri)
        g.add((s, RDF.type, KG.MaterialMileage))
        g.add((s, KG.system, Literal(m.system)))
        g.add((s, KG.materialMileageFor, URIRef(m.operator_iri)))
        g.add((s, KG.year, Literal(m.year, datatype=XSD.integer)))
        g.add((s, KG.miles, _decimal(m.miles)))
        g.add((s, KG.onshoreMiles, _decimal(m.onshore_miles)))
        for material, miles in m.by_material.items():
            g.add((s, KG["onshoreMiles" + MATERIAL_NAMES[material]], _decimal(miles)))
    return g
