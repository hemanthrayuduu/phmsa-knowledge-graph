"""What the model returns for a final order, and the schema that forces its shape."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel


class Outcome(BaseModel):
    """What the order decided for one alleged violation, with the words of the order that say so."""

    alleged_violation: str  # the violation's IRI, as the request listed it
    outcome: Literal["upheld", "withdrawn", "not decided"]
    quote: str


class OrderOutcomes(BaseModel):
    case: str  # the case's IRI
    document: str  # for example "final order"
    outcomes: list[Outcome]


class Finding(BaseModel):
    """One thing found in a narrative, with the words that show it."""

    type: str
    quote: str


class NarrativeReading(BaseModel):
    """What is read in one narrative: the cause it points to, and its findings."""

    incident: str  # the incident's IRI, as the request gave it
    cause_category: str
    cause_detail: str
    findings: list[Finding]


def _close(node: Any) -> Any:
    """The schema as structured output accepts it: every object closed, no titles or defaults."""
    if isinstance(node, dict):
        closed = {key: _close(value) for key, value in node.items() if key not in ("title", "default")}
        if closed.get("type") == "object":
            closed["additionalProperties"] = False
        return closed
    if isinstance(node, list):
        return [_close(item) for item in node]
    return node


def output_schema(model: type[BaseModel] = OrderOutcomes) -> dict[str, Any]:
    """`model`'s JSON schema for `output_config.format`, with `$defs` inlined where the SDK needs none."""
    return _close(model.model_json_schema())
