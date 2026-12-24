"""The evidence ledger: every tool result is recorded here, with an evidence ID, before any model sees it."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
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
    in the order they come back. `build_id` is the build of the first item, unless it is given. `tell`, when given,
    hears how the investigation goes, so that a page can show it: ("plan", the plan), ("evidence", an item) for each
    result, and ("write", None) before the writer starts."""

    def __init__(self, build_id: str = UNKNOWN, tell: Callable[[str, Any], None] | None = None):
        self.build_id = build_id
        self.tell = tell or (lambda what, detail: None)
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
        self.tell("evidence", item)
        return item

    @classmethod
    def of(cls, items: Sequence[Mapping[str, Any]]) -> EvidenceLedger:
        """A ledger of items that already carry their evidence IDs, as a saved ledger's do. Raises ValueError (a
        pydantic ValidationError is one) for an item that isn't an evidence item, or an ID held twice."""
        ledger = cls()
        for fields in items:
            item = EvidenceItem.model_validate(fields)
            if ledger.get(item.evidence_id) is not None:
                raise ValueError(f"{item.evidence_id} is in the ledger twice")
            if ledger.build_id == UNKNOWN:
                ledger.build_id = item.build_id
            ledger.items.append(item)
        return ledger

    def get(self, evidence_id: str) -> EvidenceItem | None:
        return next((item for item in self.items if item.evidence_id == evidence_id), None)
