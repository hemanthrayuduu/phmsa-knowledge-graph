"""Typed facts. The pipeline turns these into RDF for the rules graph and into rows for Neo4j."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel


class Operator(BaseModel):
    iri: str
    operator_id: int
    name: str | None = None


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
    system: str
    report_number: str
    operator_iri: str
    date: date
    state: str | None
    line_pipe: bool
    cause_iri: str
    fatalities: int
    injuries: int
    cost_1984: float
    barrels: float
    hvl: bool
    fire: bool
    explosion: bool
    phmsa_significant_flag: bool  # PHMSA's own label: an answer key, never an input


class AllegedViolation(BaseModel):
    iri: str
    case_iri: str
    citation: str
    section_number: str | None
    paragraph: str | None
    category_iri: str | None


class Case(BaseModel):
    iri: str
    cpf: str
    operator_iri: str
    operator_name: str | None = None
    case_type: str
    opened: date
    names: list[str] = []
    violations: list[AllegedViolation] = []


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


class MileageRecord(BaseModel):
    iri: str
    system: str
    operator_iri: str
    year: int
    state: str
    miles: float


class FactSet(BaseModel):
    operators: list[Operator] = []
    causes: list[Cause] = []
    categories: list[Category] = []
    incidents: list[Incident] = []
    cases: list[Case] = []
    sections: list[Section] = []
    mileage: list[MileageRecord] = []
