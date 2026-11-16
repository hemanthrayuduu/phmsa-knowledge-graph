"""Narrative findings in the build: only once `data/narrative-decision.json` says read all (D40), and only from the
result cache (D35: a build never calls a model). One finding at a time is also checked against the SHACL shapes here, so
the extraction can ask the model again when the shapes refuse it.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from pyshacl import validate
from rdflib import RDF, SH, XSD, Graph, Literal, URIRef
from rdflib.namespace import PROV

from phmsa_kg import config
from phmsa_kg.facts.models import FINDING_TYPES, FactSet, NarrativeFinding, NarrativeReadingFact
from phmsa_kg.facts.rdf import KG, type_iri
from phmsa_kg.ids import finding_iri, run_iri

# What the shapes say when a quote is a passage too long to be a quote: the same words as `kg:FindingShape`.
QUOTE_TOO_LONG = "A finding's quote is a short passage of the narrative: at most 600 characters, and not blank."
READ_ALL = "read all"
log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _shapes() -> Graph:
    return Graph().parse(config.SHAPES_FILE)


def shacl_problems(incident: str, found: Sequence[Any]) -> dict[int, list[str]]:
    """What the shapes say about each of the incident's findings (objects with `type`, `quote`, `start` and `end`), by
    position: only the findings the shapes refuse are listed, with the shapes' own messages. The messages hold no text
    of a narrative."""
    if not found:
        return {}
    data = Graph()
    subject, activity = URIRef(incident), URIRef(run_iri("check"))
    nodes: dict[URIRef, int] = {}
    for n, item in enumerate(found):
        node = URIRef(finding_iri(incident, "check", n))
        nodes[node] = n
        data.add((subject, KG.hasFinding, node))
        data.add((node, RDF.type, KG.Finding))
        if item.type in FINDING_TYPES:
            data.add((node, KG.findingType, type_iri(item.type)))
        data.add((node, KG.quote, Literal(item.quote)))
        data.add((node, KG.start, Literal(item.start, datatype=XSD.integer)))
        data.add((node, KG.end, Literal(item.end, datatype=XSD.integer)))
        data.add((node, PROV.wasGeneratedBy, activity))
    conforms, report, _ = validate(data, shacl_graph=_shapes(), inference="none", advanced=False)
    problems: dict[int, list[str]] = {}
    if not conforms:
        for result in report.subjects(RDF.type, SH.ValidationResult):
            focus = report.value(result, SH.focusNode)
            number = nodes.get(focus) if isinstance(focus, URIRef) else None
            if number is not None:
                problems.setdefault(number, []).extend(str(m) for m in report.objects(result, SH.resultMessage))
    return {n: sorted(set(messages)) for n, messages in problems.items()}


def read_all_decided(path: Path | None = None) -> dict[str, Any] | None:
    """The decision record when it says read all for the current prompt version; None when the file is absent, says
    stop, or was made for another version of the prompt."""
    path = Path(path) if path is not None else config.NARRATIVE_DECISION_FILE
    if not path.exists():
        return None
    try:
        record = json.loads(path.read_text())
    except json.JSONDecodeError:
        record = None
    if not isinstance(record, dict):
        log.warning("%s is not a readable decision: read as no decision", path)
        return None
    if record.get("decision") != READ_ALL or record.get("prompt_version") != config.NARRATIVE_PROMPT:
        return None
    return record  # type: ignore[no-any-return]


def build_findings(facts: FactSet, texts: dict[str, str],
                   decision_path: Path | None = None) -> tuple[list[NarrativeFinding], list[NarrativeReadingFact]]:
    """The findings and cause readings of the incidents in `facts`, from the result cache, when the decision says read
    all; otherwise nothing. `texts` are the incidents' scrubbed narratives by IRI. A reading's category is written in
    the name PHMSA's own cause for the incident uses, so the two "other" categories of the two files agree with their
    own code. Never calls a model."""
    from phmsa_kg.extract import narratives

    decision = read_all_decided(decision_path)
    if decision is None:
        return [], []
    by_iri = {c.iri: c for c in facts.causes}

    def coded(cause_iri: str) -> str:
        cause = by_iri[cause_iri]
        return by_iri[cause.broader_iri].label if cause.broader_iri else cause.label

    fallback, model = str(decision.get("batch_run") or "unknown"), str(decision.get("model", narratives.MODEL))
    version = str(decision.get("prompt_version", narratives.VERSION))
    incidents = sorted((i for i in facts.incidents if i.iri in texts), key=lambda i: i.iri)
    read = narratives.cached_readings([i.iri for i in incidents], texts)

    def run_of(iri: str) -> str:  # the batch run that read this incident (PROV activity), not the decision's run
        return read.batch_run.get(iri) or fallback

    found: list[NarrativeFinding] = []
    readings: list[NarrativeReadingFact] = []
    for incident in incidents:
        checked = read.kept.get(incident.iri)
        if checked is None:
            continue
        for n, item in enumerate(checked.findings):
            found.append(NarrativeFinding(
                iri=finding_iri(incident.iri, version, n), incident_iri=incident.iri, type=item.type,  # type: ignore[arg-type]
                quote=item.quote, start=item.start, end=item.end, run=run_of(incident.iri), model=model, prompt_version=version))
        if checked.cause_category:
            category, own = checked.cause_category, coded(incident.cause_iri)
            same = narratives.canonical_category(category) == narratives.canonical_category(own)
            readings.append(NarrativeReadingFact(incident_iri=incident.iri, category=own if same else category,
                                                 run=run_of(incident.iri), model=model, prompt_version=version))
    return found, readings
