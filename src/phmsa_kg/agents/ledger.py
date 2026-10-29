"""The evidence ledger: every tool result is recorded here, with an evidence ID, before any model sees it."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel


class EvidenceItem(BaseModel):
    evidence_id: str  # E1, E2, ... in call order
    tool: str
    arguments: dict[str, Any]
    build_id: str  # the build the database held when the tool ran
    values: dict[str, Any] | list[Any]
    sources: list[str]  # IRIs of the graph nodes the values come from
    retrieved_at: str  # UTC, ISO 8601


class EvidenceLedger:
    def __init__(self, build_id: str):
        self.build_id = build_id
        self.items: list[EvidenceItem] = []

    def record(self, tool: str, arguments: dict[str, Any], values: dict[str, Any] | list[Any],
               sources: list[str]) -> EvidenceItem:
        item = EvidenceItem(evidence_id=f"E{len(self.items) + 1}", tool=tool, arguments=arguments,
                            build_id=self.build_id, values=values, sources=sources,
                            retrieved_at=datetime.now(UTC).isoformat(timespec="seconds"))
        self.items.append(item)
        return item

    def get(self, evidence_id: str) -> EvidenceItem | None:
        return next((item for item in self.items if item.evidence_id == evidence_id), None)
