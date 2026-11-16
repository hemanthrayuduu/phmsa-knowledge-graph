"""Typed facts. The pipeline turns these into RDF for the rules graph and into rows for Neo4j."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel


class Operator(BaseModel):
    iri: str
    operator_id: int
    name: str | None = None  # from the latest filing that gives one
    aliases: list[str] = []  # the other names the operator has filed under, sorted


class Manufacturer(BaseModel):
    """A pipe manufacturer: one name, and the spellings the incident files write for it."""

    iri: str
    name: str
    spellings: list[str] = []


class Cause(BaseModel):
    """A SKOS concept: a PHMSA cause category (no broader) or a sub-cause (broader = its category)."""

    iri: str
    label: str
    broader_iri: str | None = None


class Category(BaseModel):
    """A SKOS concept: one of PHMSA's violation categories."""

    iri: str
    label: str


class Incident(BaseModel):
    iri: str
    file: Literal["hl", "gt"]  # the PHMSA file it came from: the `hl` or `gt` in its IRI
    system: Literal["hl", "gt", "gg", "ungs"]
    report_number: str
    operator_iri: str
    date: date
    state: str | None
    line_pipe: bool
    cause_iri: str
    fatalities: int
    injuries: int
    cost_1984: float
    barrels: float | None  # None for gas: the gas file has no barrels
    hvl: bool
    fire: bool
    explosion: bool
    phmsa_significant_flag: bool  # PHMSA's own label: an answer key, never an input
    gathering_type: Literal["a", "b", "c", "offshore"] | None = None
    offshore: bool = False
    material: str | None = None
    installation_year: int | None = None
    mileage_unit_iri: str | None = None
    manufacturer_as_written: str | None = None  # PIPE_MANUFACTURER, stripped
    manufacturer_iri: str | None = None  # through the lookup; None when unknown or the spelling isn't in the table


class AllegedViolation(BaseModel):
    iri: str
    case_iri: str
    citation: str
    section_number: str | None
    paragraph: str | None
    category_iri: str | None
    paragraph_iri: str | None = None  # the deepest paragraph of the section along the citation's path
    paragraph_exact: bool = False  # the whole path exists in the section
    version_iri: str | None = None  # the wording in force when the case opened
    wording_may_differ: bool = False  # a rule of Parts 191, 192 or 195 whose wording then is unknown


class Case(BaseModel):
    iri: str
    cpf: str
    operator_iri: str
    operator_name: str | None = None
    case_type: str
    opened: date
    region: str | None = None
    status: Literal["open", "closed"] | None = None
    closed: date | None = None
    proposed_penalty: float | None = None
    assessed_penalty: float | None = None
    final_order: date | None = None
    names: list[str] = []
    reports_named: int = 0  # the liquid and gas report numbers the case names, whether or not an incident resolves
    violations: list[AllegedViolation] = []


class Paragraph(BaseModel):
    """One labelled paragraph of a section."""

    iri: str
    section_number: str
    path: tuple[str, ...]  # (`c`, `3`) for 195.402(c)(3)
    label: str  # as published, for example (3)
    parent_iri: str | None = None
    text: str


class DefinedTerm(BaseModel):
    """A term a section defines, with the part, subpart or section the definition applies to."""

    iri: str
    label: str
    section_number: str
    definition: str
    scope_kind: Literal["part", "subpart", "section"]
    scope_part: int
    scope_subpart: str | None = None


class SectionVersion(BaseModel):
    """One dated wording of a section."""

    iri: str
    section_number: str
    in_force_from: date
    in_force_until: date | None = None
    substantive: bool
    removed: bool
    text: str | None = None


class Section(BaseModel):
    iri: str
    number: str
    part: int
    title: str
    subpart: str | None = None
    subpart_title: str | None = None
    text: str | None = None
    stub: bool = False
    refers_to: list[str] = []  # section numbers
    paragraphs: list[Paragraph] = []
    amended: list[date] = []  # the dates in its amendment notes, and in the notes of the part or subpart it is in
    amendments_complete: bool = True  # False when a note sends the reader to the List of CFR Sections Affected


class DecadeMileage(BaseModel):
    """One operator's miles of pipe in one system, year and state, and the decade the onshore miles were installed."""

    iri: str
    system: str  # hl, gt, gg-a, gg-b, gg-c or gg-offshore
    operator_iri: str
    year: int
    state: str
    miles: float
    onshore_miles: float
    by_decade: dict[str, float] = {}  # onshore miles by decade installed; zero buckets are left out
    reports: list[str] = []  # the report numbers the miles come from


class MaterialMileage(BaseModel):
    """One operator's miles of pipe in one system and year (no state), and the material the onshore miles are."""

    iri: str
    system: str  # hl, gt, gg-a, gg-b, gg-c or gg-offshore
    operator_iri: str
    year: int
    miles: float
    onshore_miles: float
    by_material: dict[str, float] = {}  # onshore miles by material; zero buckets are left out
    reports: list[str] = []  # the report numbers the miles come from


class FinalOrder(BaseModel):
    """The final or consent order of a case in the snapshot's sample, from its manifest."""

    iri: str
    case_iri: str
    cpf: str
    doc_type: str
    date: date
    url: str
    words: int


class OrderOutcome(BaseModel):
    """What a final order decided for one alleged violation, from the maintainer's hand labels (Decision 4)."""

    violation_iri: str
    order_iri: str
    outcome: Literal["upheld", "withdrawn"]
    where: str | None = None  # the page or paragraph the maintainer read it in
    quote: str | None = None  # a hand label holds none; the model's quotes never reach the graph
    decided_by: str = "maintainer's hand label"


FINDING_TYPES = ("missed_by_inspection", "prior_failure_here", "contributing_condition", "action_taken",
                 "cause_uncertain")


class NarrativeFinding(BaseModel):
    """What the model found in one narrative: one of five types, with the words it rests on and where they stand."""

    iri: str
    incident_iri: str
    type: Literal["missed_by_inspection", "prior_failure_here", "contributing_condition", "action_taken",
                  "cause_uncertain"]
    quote: str
    start: int
    end: int
    run: str  # the run the findings were read in
    model: str
    prompt_version: str


class NarrativeReadingFact(BaseModel):
    """The cause category the model read in an incident's narrative, in the name PHMSA's own cause for it uses."""

    incident_iri: str
    category: str
    run: str
    model: str
    prompt_version: str


class FactSet(BaseModel):
    operators: list[Operator] = []
    manufacturers: list[Manufacturer] = []
    causes: list[Cause] = []
    categories: list[Category] = []
    incidents: list[Incident] = []
    cases: list[Case] = []
    sections: list[Section] = []
    terms: list[DefinedTerm] = []
    versions: list[SectionVersion] = []
    mileage: list[DecadeMileage] = []
    material_mileage: list[MaterialMileage] = []
    final_orders: list[FinalOrder] = []
    order_outcomes: list[OrderOutcome] = []
    findings: list[NarrativeFinding] = []  # only once the read-all decision is made (D40)
    readings: list[NarrativeReadingFact] = []
