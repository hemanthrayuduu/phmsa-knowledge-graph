"""The domain MCP server (stdio only, no port): the graph tools as evidence items.

Each tool runs its query on a worker thread and waits at most `guards.TIMEOUT` seconds. A failing or slow query becomes
an MCP error result (`isError`) with a scrubbed message, never an exception that ends the session. A result is an
evidence item without an evidence ID: the client's ledger numbers it.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Literal

import anyio
import neo4j
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.tools import Tool

from phmsa_kg import config
from phmsa_kg.analytics.graph import AS_OF_LATEST
from phmsa_kg.mcp_server import guards
from phmsa_kg.mcp_server.evidence import Evidence
from phmsa_kg.mcp_server.graph_tools import GraphTools

System = Literal["hl", "gt"]
INSTRUCTIONS = ("Read-only tools over the PHMSA pipeline-safety knowledge graph. Every result is an evidence item: "
                "the tool, its arguments, the build, the values, the IRIs of the sources and when it was read. Every "
                "tool takes as_of, a date: facts after it are ignored, and saved analytics are read at the latest "
                "date saved on or before it.")


async def run(call: Callable[[], Evidence]) -> Evidence:
    """Run a blocking tool on a worker thread, stop waiting after the timeout, and scrub any error."""
    try:
        with anyio.fail_after(guards.TIMEOUT):
            return await anyio.to_thread.run_sync(call, abandon_on_cancel=True)
    except TimeoutError:
        raise ToolError(f"The query took longer than {guards.TIMEOUT} seconds, so it was stopped.") from None
    except Exception as failure:  # noqa: BLE001  a driver, query or value error: the model reads the message, secrets removed
        raise ToolError(guards.scrub_secrets(f"{type(failure).__name__}: {failure}")) from None


def strict(tool: Tool) -> Tool:
    """The tool with a closed input schema: an argument it doesn't name is an error, not ignored."""
    tool.parameters["additionalProperties"] = False
    model = tool.fn_metadata.arg_model
    model.model_config["extra"] = "forbid"
    model.model_rebuild(force=True)
    return tool


def build_server(driver, rules=None, embedder=None) -> MCPServer:
    graph = GraphTools(driver, rules, embedder)

    async def rank_operators(state: str, system: System, k: int = 10, as_of: date = AS_OF_LATEST) -> Evidence:
        """The top k ranked units (operator in a state and system) with their risk scores and model version, from
        the latest saved assessments on or before as_of. State is a two-letter code. k is from 1 to 50."""
        return await run(lambda: graph.rank_operators(state, system, k, as_of))

    async def explain_score(operator_id: int, state: str, system: System, as_of: date = AS_OF_LATEST) -> Evidence:
        """The top factors of one unit's saved risk score, each with its feature value and the facts behind it: the
        unit's significant incidents and its most-cited rule sections. A score belongs to an operator, a state and a
        system together."""
        return await run(lambda: graph.explain_score(operator_id, state, system, as_of))

    async def incident_rates(dimension: Literal["decade", "material"], system: System, state: str | None = None,
                             cause: str | None = None, as_of: date = AS_OF_LATEST) -> Evidence:
        """Line-pipe incidents per 1,000 mile-years for each decade the item involved was installed (per state, or
        national with no state) or for each material (national only), with the incidents and mileage records behind
        them. A rate the annual-report form can't support is null, with its reason. cause is a top-level cause
        category, like CORROSION FAILURE."""
        return await run(lambda: graph.incident_rates(dimension, system, state, cause, as_of))

    async def incident_counts(field: Literal["manufacturer", "cause", "material"], system: System,
                              state: str | None = None, as_of: date = AS_OF_LATEST) -> Evidence:
        """Counts and shares of the line-pipe incidents by manufacturer, cause category or material, and how many
        incidents fill that field at all (few name a manufacturer)."""
        return await run(lambda: graph.incident_counts(field, system, state, as_of))

    async def operator_communities(system: System, as_of: date = AS_OF_LATEST) -> Evidence:
        """The saved communities of operators whose incidents have similar causes: each with its size, its top
        causes and shares, and up to 10 member operators."""
        return await run(lambda: graph.operator_communities(system, as_of))

    async def similar_operators(operator_id: int, k: int = 5, as_of: date = AS_OF_LATEST) -> Evidence:
        """The k operators most like one operator by the causes of their incidents and the violation categories of
        their enforcement cases, most similar first, each with its similarity (cosine, -1 to 1). Only the 5 most
        similar are saved for each operator."""
        return await run(lambda: graph.similar_operators(operator_id, k, as_of))

    async def operator_community(operator_id: int, system: System, as_of: date = AS_OF_LATEST) -> Evidence:
        """The saved community one operator is in: its number and size, its top causes with their shares, and up to
        10 of its members' names."""
        return await run(lambda: graph.operator_community(operator_id, system, as_of))

    async def cited_sections(cause_category: str, system: System, as_of: date = AS_OF_LATEST) -> Evidence:
        """The rule sections cited most often, as alleged violations, in enforcement cases that name incidents of a
        top-level cause category (or its sub-causes) in a system. Every citation is alleged, never proven."""
        return await run(lambda: graph.cited_sections(cause_category, system, as_of))

    async def operator_profile(operator_id: int, state: str, system: System, as_of: date = AS_OF_LATEST) -> Evidence:
        """An operator's incidents in a state and system since 2010: counts, the top 5 cause categories, the 5
        latest significant incidents and the latest complete year's onshore miles."""
        return await run(lambda: graph.operator_profile(operator_id, state, system, as_of))

    async def enforcement_history(operator_id: int, since_year: int = 2016, as_of: date = AS_OF_LATEST) -> Evidence:
        """An operator's enforcement cases opened since a year: counts by type, penalty totals and the 5 most-cited
        rule sections. Every citation is alleged, not proven."""
        return await run(lambda: graph.enforcement_history(operator_id, since_year, as_of))

    async def find_operator(name: str, as_of: date = AS_OF_LATEST) -> Evidence:
        """Turn a company named in a question into an operator ID: up to 10 operators whose name or alias matches,
        ignoring case and punctuation, with how each matched. When several match it returns them all and the caller
        chooses: it never picks one."""
        return await run(lambda: graph.find_operator(name, as_of))

    tools = [strict(Tool.from_function(function)) for function in (
        rank_operators, explain_score, incident_rates, incident_counts, operator_communities, similar_operators,
        operator_community, cited_sections, operator_profile, enforcement_history, find_operator)]
    return MCPServer("phmsa-kg", instructions=INSTRUCTIONS, tools=tools)


def main() -> None:
    """Serve the tools over stdio until the client closes it. Neo4j is opened on the first query, not here."""
    uri, user, password = config.neo4j_settings()
    with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
        build_server(driver).run("stdio")

