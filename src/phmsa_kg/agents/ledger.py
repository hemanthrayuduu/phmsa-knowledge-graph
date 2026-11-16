"""The evidence ledger: every tool result is recorded here, with an evidence ID, before any model sees it."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel

UNKNOWN = "unknown"


class EvidenceItem(BaseModel):
    evidence_id: str  # E1, E2, ... in the order the results came back
    tool: str
    arguments: dict[str, Any]
    build_id: str  # the build the database held when the tool ran
    values: dict[str, Any] | list[Any]
    sources: list[str]  # IRIs of the graph nodes the values come from
    retrieved_at: str  # UTC, ISO 8601, when the server read it


class EvidenceLedger:
    """One investigation's evidence. The server's items carry no ID (it answers many clients); the ledger numbers them
    in the order they come back. `build_id` is the build of the first item, unless it is given."""

    def __init__(self, build_id: str = UNKNOWN):
        self.build_id = build_id
        self.items: list[EvidenceItem] = []
        self.tool_calls = 0  # every tool call of the investigation, recorded or not: the cap counts these

    def record(self, evidence: BaseModel | Mapping[str, Any]) -> EvidenceItem:
        """Number an evidence item (an `Evidence`, or its fields as a mapping) and keep it. Returns the ledger item."""
        fields = evidence.model_dump() if isinstance(evidence, BaseModel) else dict(evidence)
        fields.pop("evidence_id", None)  # the ledger's number, never one that came with the item
        item = EvidenceItem(evidence_id=f"E{len(self.items) + 1}", **fields)
        if self.build_id == UNKNOWN:
            self.build_id = item.build_id
        self.items.append(item)
        return item

    def get(self, evidence_id: str) -> EvidenceItem | None:
        return next((item for item in self.items if item.evidence_id == evidence_id), None)
