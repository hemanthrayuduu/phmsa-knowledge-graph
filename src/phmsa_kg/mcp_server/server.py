"""The domain MCP server (stdio only, no port): the graph tools as evidence items.

Each tool runs its query on a worker thread and waits at most `guards.TIMEOUT` seconds. A failing or slow query becomes
an MCP error result (`isError`) with a scrubbed message, never an exception that ends the session. A result is an
evidence item without an evidence ID: the client's ledger numbers it.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any, Literal

import anyio
import neo4j
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.tools import Tool

from phmsa_kg import config
from phmsa_kg.analytics.graph import AS_OF_LATEST
from phmsa_kg.embed import local_embedder
from phmsa_kg.mcp_server import guards
from phmsa_kg.mcp_server.evidence import Evidence, evidence
from phmsa_kg.mcp_server.graph_tools import GraphTools
from phmsa_kg.mcp_server.memory import Memory
from phmsa_kg.mcp_server.narrative_tools import NarrativeTools
from phmsa_kg.mcp_server.record_tools import RecordTools
from phmsa_kg.mcp_server.rules import RulesError, open_rules
from phmsa_kg.mcp_server.rules_tools import NO_STORE, RulesTools

System = Literal["hl", "gt"]
INSTRUCTIONS = ("Read-only tools over the PHMSA pipeline-safety knowledge graph, and save_investigation, the one "
                "write. Every other result is an evidence item: the tool, its arguments, the build, the values, the "
                "IRIs of the sources and when it was read. The graph tools take as_of, a date: facts after it are "
                "ignored, and saved analytics are read at the latest date saved on or before it.")


async def run[T](call: Callable[[], T], timed: bool = True) -> T:
    """Run a blocking tool on a worker thread, stop waiting after the timeout, and scrub any error. A call that keeps
    its own time limit (a free-form query on rdflib, whose lane knows when one runs on past it) passes `timed=False`."""
    try:
        with anyio.fail_after(guards.TIMEOUT if timed else None):
            return await anyio.to_thread.run_sync(call, abandon_on_cancel=timed)
    except TimeoutError:
        raise ToolError(f"The query took longer than {guards.TIMEOUT} seconds, so it was stopped.") from None
    except Exception as failure:  # noqa: BLE001  a driver, query or value error: the model reads the message, secrets removed
        raise ToolError(guards.scrub_secrets(f"{type(failure).__name__}: {failure}")) from None


in_thread = run  # `run` by another name, for the tool whose argument is called run


def strict(tool: Tool) -> Tool:
    """The tool with a closed input schema: an argument it doesn't name is an error, not ignored."""
    tool.parameters["additionalProperties"] = False
    model = tool.fn_metadata.arg_model
    model.model_config["extra"] = "forbid"
    model.model_rebuild(force=True)
    return tool


def build_server(driver, rules=None, embedder=None) -> MCPServer:
    graph = GraphTools(driver, rules, embedder)
    rule_tools, narratives, records = RulesTools(graph), NarrativeTools(graph), RecordTools(graph)
    memory = Memory(graph)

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

    async def cited_sections(cause_category: str, system: System | None = None,
                             as_of: date = AS_OF_LATEST) -> Evidence:
        """The rule sections cited most often, as alleged violations, in enforcement cases that name incidents of a
        cause: a top-level category (with its sub-causes) or a sub-cause, written "NAME (under CATEGORY)" when the
        name occurs under two categories. Leave out `system` for all systems, each case counted once. Every citation
        is alleged, never proven."""
        return await run(lambda: graph.cited_sections(cause_category, system, as_of))

    async def operator_profile(operator_id: int, state: str, system: System, as_of: date = AS_OF_LATEST) -> Evidence:
        """An operator's incidents in a state and system since 2010: counts, the top 5 cause categories, the 5
        latest significant incidents and the onshore miles of the latest report year already due on `as_of`."""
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

    async def sections_for_topic(topic: str, part: int | None = None) -> Evidence:
        """Rule sections about a topic: those whose title or subpart title holds it, then the nearest rule text by
        meaning (when the vector index is there), at most 10, each with number, title and a 2,000-character excerpt.
        part is 191, 192 or 195."""
        return await run(lambda: rule_tools.sections_for_topic(topic, part))

    async def follow_references(section: str, depth: int = 1) -> Evidence:
        """The sections a rule section refers to, and those they refer to, to a depth of at most 3: at most 50
        references, with truncated true when there were more."""
        return await run(lambda: rule_tools.follow_references(section, depth))

    async def section_text(section: str, on: date | None = None) -> Evidence:
        """The wording of a rule section in force on a date (the latest as-of date when none is given), with the dates
        of every wording held. Before the eCFR's history, or where the amendment record is incomplete, it gives
        wording_may_differ and no wording."""
        return await run(lambda: rule_tools.section_text(section, on))

    async def check_significance(incident: str) -> Evidence:
        """Whether an incident is significant by the project's own rules, the criteria that fired and the facts they
        used. incident is the system and report number, like hl/20100181. PHMSA's own flag is never read."""
        return await run(lambda: records.check_significance(incident))

    async def narrative_evidence(incident: str, as_of: date = AS_OF_LATEST) -> Evidence:
        """One incident's coded cause, its narrative text in chunks, and any findings with their quotes and offsets.
        It says when a model's reading of the cause disagrees with the coded one. incident is like hl/20100181."""
        return await run(lambda: narratives.narrative_evidence(incident, as_of))

    async def search_narratives(text: str, k: int = 8, system: System | None = None, state: str | None = None,
                                cause: str | None = None, as_of: date = AS_OF_LATEST) -> Evidence:
        """The incident narrative chunks nearest in meaning to a text, with their incidents, optionally for one
        system, state or top-level cause category. Without the local embedding model it says no vector index."""
        return await run(lambda: narratives.search_narratives(text, k, system, state, cause, as_of))

    async def describe_record(iri: str) -> Evidence:
        """The properties of one incident, enforcement case, alleged violation, section or operator, by its IRI.
        Only an allow-listed set of properties is returned."""
        return await run(lambda: records.describe_record(iri))

    async def sparql(query: str) -> Evidence:
        """A free-form read-only SPARQL query over the rule graphs: SELECT, ASK, CONSTRUCT or DESCRIBE only, with no
        SERVICE, no FROM and no unbounded property path (*, + or !). 50 rows at most: a LIMIT over 50 becomes 50, and
        LIMIT 50 is added when there is none. Prefer the other tools: use this when none fits."""
        def call() -> Evidence:
            store = graph.rules
            if store is None:
                raise RulesError(NO_STORE)
            result = store.run(query)
            values = {"store": store.store, "kind": result["kind"], "rows": result["rows"],
                      "truncated": result["truncated"]}
            return evidence("sparql", {"query": query}, values, [], store.build_id)

        return await run(call, timed=not getattr(graph.rules, "keeps_time", False))  # GraphDB: the server's deadline

    async def cypher(query: str) -> Evidence:
        """A free-form read-only Cypher query over the incident graph in Neo4j, run as written in a read transaction:
        50 rows at most. Refused: LOAD CSV, USE, any write clause (CREATE, MERGE, SET, DELETE, REMOVE, DETACH,
        FOREACH), the apoc and gds plugins, more than one statement, and any CALL but db.labels, db.relationshipTypes,
        db.propertyKeys and db.schema.visualization. Return named properties. Prefer the other tools: use this when
        none fits."""
        return await run(lambda: graph.cypher(query))

    async def recall_investigations(operator_id: int, k: int = 5, include_client_saved: bool = False) -> Evidence:
        """The latest saved investigations about an operator, newest first, each with its question, its checked
        brief or answer, who saved it and the build it was made on: earlier_build is true when that is not the build
        loaded now. Those an MCP client saved (saved_by client) were checked only against the ledger they came with,
        so they are left out unless include_client_saved is true."""
        return await run(lambda: memory.recall_investigations(operator_id, k, include_client_saved))

    async def save_investigation(result: dict[str, Any], ledger: list[dict[str, Any]],
                                 run: dict[str, Any]) -> dict[str, str]:
        """Save a finished, checked investigation (the one write): an Investigation node with its question, result,
        evidence ledger and PROV-O properties, linked ABOUT its operators and CITES the records its claims cite.
        run gives run_id, setup (single or multi), model and prompt_versions. The citation check runs again on the
        result against the ledger: when any claim fails, nothing is saved. A run_id saved already is refused, never
        overwritten. Every save through this tool is marked saved_by client. Returns the investigation's IRI."""
        return await in_thread(lambda: memory.save_investigation(result, ledger, run, saved_by="client"))

    tools = [strict(Tool.from_function(function)) for function in (
        rank_operators, explain_score, incident_rates, incident_counts, operator_communities, similar_operators,
        operator_community, cited_sections, operator_profile, enforcement_history, find_operator,
        sections_for_topic, follow_references, section_text, check_significance, narrative_evidence,
        search_narratives, describe_record, sparql, cypher, recall_investigations, save_investigation)]
    return MCPServer("phmsa-kg", instructions=INSTRUCTIONS, tools=tools)


def main() -> None:
    """Serve the tools over stdio until the client closes it. Neo4j is opened on the first query, not here."""
    uri, user, password = config.neo4j_settings()
    with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
        embedder, _ = local_embedder()  # None without the model: search_narratives then says no vector index
        build_server(driver, open_rules(), embedder).run("stdio")

