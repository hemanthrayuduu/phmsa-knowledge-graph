"""IRIs minted from source keys, so every rebuild gives every thing the same identifier."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date

from phmsa_kg.config import ID

BUILD_ID = re.compile(r"(?:all|slice)-\d{8}T\d{6}Zx*")  # a build's ID, as `phmsa-kg build` writes it
_SECTION_CITATION = re.compile(r"^(\d{2,3}\.\d+[a-z]?)((?:\([0-9a-zA-Z]+\))*)$")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def operator_iri(operator_id: int) -> str:
    return f"{ID}operator/{operator_id}"


def incident_iri(system: str, report_number: str) -> str:
    return f"{ID}incident/{system}/{report_number}"


def case_iri(cpf: str) -> str:
    return f"{ID}case/{cpf}"


def final_order_iri(cpf: str) -> str:
    """The final or consent order of a case: `…/case/320155009/order`."""
    return f"{ID}case/{cpf}/order"


def violation_iri(cpf: str, citation: str) -> str:
    """`195.402(c)(3)` becomes `…/violation/195.402-c-3`; anything else is slugged as written."""
    match = _SECTION_CITATION.match(citation.strip())
    if match:
        key = match.group(1) + "".join("-" + label for label in re.findall(r"\(([0-9a-zA-Z]+)\)", match.group(2)))
    else:
        key = slug(citation)
    return f"{case_iri(cpf)}/violation/{key}"


def section_iri(number: str) -> str:
    return f"{ID}cfr/49/{number}"


def paragraph_iri(section: str, path: Sequence[str]) -> str:
    """`195.402`, [`c`, `3`] gives `…/cfr/49/195.402/c/3`."""
    return "/".join([section_iri(section), *path])


def version_iri(section: str, day: date) -> str:
    return f"{section_iri(section)}/version/{day.isoformat()}"


def term_iri(section: str, label: str) -> str:
    return f"{ID}term/{section}/{slug(label)}"


def cause_iri(category: str, detail: str | None = None) -> str:
    return f"{ID}cause/{slug(category)}" + (f"/{slug(detail)}" if detail else "")


def category_iri(name: str) -> str:
    return f"{ID}violation-category/{slug(name)}"


def mileage_iri(system: str, operator_id: int, year: int, state: str) -> str:
    return f"{ID}mileage/{system}/{operator_id}/{year}/{state}"


def material_mileage_iri(system: str, operator_id: int, year: int) -> str:
    return f"{ID}mileage/{system}/{operator_id}/{year}"


def manufacturer_iri(name: str) -> str:
    return f"{ID}manufacturer/{slug(name)}"


def scheme_iri(name: str) -> str:
    return f"{ID}scheme/{name}"


def build_iri(build_id: str) -> str:
    return f"{ID}build/{build_id}"


def snapshot_source_iri(tag: str, source: str) -> str:
    """One source of a data snapshot, for example `…/snapshot/data-2026-11/phmsa-incidents`."""
    return f"{ID}snapshot/{tag}/{source}"


def risk_iri(model_version: str, as_of: date, system: str, operator_id: int, state: str) -> str:
    return f"{ID}risk/{model_version}/{as_of.isoformat()}/{system}/{operator_id}/{state}"


def community_iri(system: str, as_of: date, number: int) -> str:
    return f"{ID}community/{system}/{as_of.isoformat()}/{number}"


def investigation_iri(run_id: str) -> str:
    """A saved investigation, named by the run that made it: `…/investigation/20261120T140311Z-a1b2`."""
    return f"{ID}investigation/{run_id}"


def finding_iri(incident: str, version: str, n: int) -> str:
    """A narrative finding: `…/incident/hl/20100181/finding/narrative-v1/0` (the prompt version, then the order)."""
    return f"{incident}/finding/{version}/{n}"


def run_iri(run_id: str) -> str:
    """One run of the agents: the PROV-O activity that generated an investigation."""
    return f"{ID}run/{run_id}"
