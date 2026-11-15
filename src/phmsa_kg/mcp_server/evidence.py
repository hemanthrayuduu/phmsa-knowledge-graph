"""The evidence item a tool returns: the architecture's evidence item format, without the evidence ID.

A server answers many clients, so it can't number the items. The client's orchestrator gives each item an ID, in the
order it saw them, before any model reads it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from phmsa_kg.mcp_server import guards


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    arguments: dict[str, Any]
    build_id: str  # the build the database held when the tool ran
    values: dict[str, Any]
    sources: list[str]  # IRIs of the graph nodes the values come from, at most MAX_SOURCES
    retrieved_at: str  # UTC, ISO 8601


def evidence(tool: str, arguments: dict[str, Any], values: dict[str, Any], sources: list[str],
             build_id: str) -> Evidence:
    """The item for a result: sources unique and capped, values cut to the size limit."""
    def item(candidate: dict[str, Any]) -> Evidence:
        return Evidence(tool=tool, arguments=arguments, build_id=build_id, values=candidate,
                        sources=list(dict.fromkeys(sources))[:guards.MAX_SOURCES],
                        retrieved_at=datetime.now(UTC).isoformat(timespec="seconds"))

    return item(guards.fit(values, lambda candidate: len(item(candidate).model_dump_json())))
