"""The agents' side of the domain MCP server: the tools a model gets, with the evidence ledger in front of every one.

`open_tools()` starts the domain server (`phmsa-kg mcp serve`) over stdio. The agents never use the official Neo4j
server: its `read-cypher` can run `LOAD CSV` over http, which Neo4j 5 Community can't switch off (`docs/mcp-clients.md`).
Free-form Cypher goes through the domain server's own guarded `cypher` tool.

`ToolBox.runner_tools` turns the server's tools into tool-runner tools with the SDK's `async_mcp_tool`, over a session
that records: each call goes to the server, the evidence item that comes back is recorded in the ledger and given its
evidence ID, and the ledger item is what the tool returns. An error result is recorded too, as an item whose only
value is the (scrubbed) error, and passed on as an error holding that item. So a model only ever reads what the ledger
holds. Every call is traced by its name, the hash of its arguments and the size of its result, and an investigation
stops at `MAX_TOOL_CALLS`.

`ToolBox.save` is the agents' one write: it saves a checked investigation straight to Neo4j as `agent`, through
`Memory`, which checks it again. The server's `save_investigation` tool is for other MCP clients, and marks every save
it makes `client`; the agents' recall leaves those out unless the code asks, and a model can't ask.
"""

from __future__ import annotations

import asyncio
import copy
import os
import sys
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import ExitStack, asynccontextmanager
from datetime import UTC, date, datetime
from typing import Any

import neo4j
from anthropic.lib.tools.mcp import async_mcp_tool
from mcp import Client, StdioServerParameters
from mcp.types import CallToolResult, TextContent, Tool
from pydantic import ValidationError

from phmsa_kg import config
from phmsa_kg.agents.ledger import UNKNOWN, EvidenceLedger
from phmsa_kg.llm.trace import Trace
from phmsa_kg.mcp_server.graph_tools import GraphTools
from phmsa_kg.mcp_server.guards import scrub_secrets
from phmsa_kg.mcp_server.memory import Memory

MAX_TOOL_CALLS = 40  # per investigation: past it, every tool returns an error result
STRICT = True  # strict tool schemas, with tool_choice auto
MAX_STRICT_TOOLS, MAX_STRICT_OPTIONAL = 20, 24  # the API refuses more strict tools, or more optional parameters
                                                # across their schemas, in one request
CODE_ONLY = frozenset({"save_investigation"})  # the code saves an investigation; no model is given the tool
RECALL, CLIENT_SAVES = "recall_investigations", "include_client_saved"  # an argument the code sets, never a model
SERVER_ENV = ("NEO4J_PASSWORD", "GRAPHDB_READER_PASSWORD", "PHMSA_KG_CACHE_DIR", "TMPDIR", "LANG")  # what it needs


def server_parameters() -> StdioServerParameters:
    """`phmsa-kg mcp serve` from this interpreter, in the repository. The server reads its passwords from the
    environment or `.env`; nothing else of this process's environment, the API key included, goes along."""
    env = {key: os.environ[key] for key in SERVER_ENV if key in os.environ}
    return StdioServerParameters(command=sys.executable, args=["-m", "phmsa_kg.cli", "mcp", "serve"], env=env,
                                 cwd=str(config.ROOT))


def _error(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


def _text(result: CallToolResult) -> str:
    return " ".join(block.text for block in result.content if isinstance(block, TextContent))


def fits_strict(schemas: Sequence[dict[str, Any]]) -> bool:
    """Whether these tool schemas can all be strict in one request: at most MAX_STRICT_TOOLS tools and at most
    MAX_STRICT_OPTIONAL optional parameters across them."""
    optional = sum(len(set(s.get("properties", {})) - set(s.get("required", []))) for s in schemas)
    return len(schemas) <= MAX_STRICT_TOOLS and optional <= MAX_STRICT_OPTIONAL


class _Recording:
    """The session `async_mcp_tool` calls: it sends each call on to the server and records what comes back."""

    def __init__(self, box: ToolBox, ledger: EvidenceLedger, trace: Trace, role: str, prompt_version: str,
                 as_of: date | None, include_client_saved: bool):
        self.box, self.ledger, self.trace = box, ledger, trace
        self.role, self.prompt_version, self.as_of = role, prompt_version, as_of
        self.include_client_saved = include_client_saved

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None, **_: Any) -> CallToolResult:
        arguments = dict(arguments or {})
        if self.as_of is not None and "as_of" in self.box.parameters(name) and "as_of" not in arguments:
            arguments["as_of"] = self.as_of.isoformat()  # the investigation's date, when the model gives none
        if name == RECALL:
            arguments[CLIENT_SAVES] = self.include_client_saved  # the code's choice, whatever the model sent
        started = time.monotonic()
        result = await self._call(name, arguments)
        self.trace.tool_step(role=self.role, name=name, args=arguments, result=_text(result),
                             latency=time.monotonic() - started, prompt_version=self.prompt_version)
        return result

    async def _call(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        if self.ledger.tool_calls >= MAX_TOOL_CALLS:
            return _error(f"This investigation has used its {MAX_TOOL_CALLS} tool calls. Work with the evidence "
                          "already gathered.")
        self.ledger.tool_calls += 1  # counted before the call, so calls running side by side can't pass the cap
        result = await self.box.client.call_tool(name, arguments)
        if result.is_error:  # recorded too, so what the model reads is still a ledger item
            item = self.ledger.record({
                "tool": name, "arguments": arguments, "build_id": self.ledger.build_id,
                "values": {"error": scrub_secrets(_text(result))}, "sources": [],
                "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds")})
            return _item_result(item, error=True)
        try:
            item = self.ledger.record(result.structured_content or {})
        except ValidationError:
            return _error(f"{name} returned no evidence item, so its result was not used.")
        if self.trace.build_id == UNKNOWN:
            self.trace.build_id = item.build_id
        return _item_result(item)


def _item_result(item: Any, error: bool = False) -> CallToolResult:
    """What the runner hands the model: the ledger item, and nothing else."""
    return CallToolResult(content=[TextContent(type="text", text=item.model_dump_json())],
                          structured_content=item.model_dump(), is_error=error)


def _for_a_model(tool: Tool) -> Tool:
    """The tool as a model sees it: without the arguments the code sets."""
    if tool.name != RECALL:
        return tool
    schema = copy.deepcopy(tool.input_schema or {})
    schema.get("properties", {}).pop(CLIENT_SAVES, None)
    if CLIENT_SAVES in schema.get("required", []):
        schema["required"] = [name for name in schema["required"] if name != CLIENT_SAVES]
    return tool.model_copy(update={"input_schema": schema})


class ToolBox:
    """The domain server's tools, for the tool runner, and the save. `memory` saves to Neo4j; None when there is no
    database to save to."""

    def __init__(self, client: Client, tools: Sequence[Tool], memory: Memory | None = None):
        self.client = client
        self.tools = {tool.name: tool for tool in tools}
        self.memory = memory

    def parameters(self, name: str) -> set[str]:
        return set((self.tools[name].input_schema or {}).get("properties", {}))

    def runner_tools(self, ledger: EvidenceLedger, names: Sequence[str] | None, trace: Trace, *,
                     role: str = "investigator", prompt_version: str = "", as_of: date | None = None,
                     include_client_saved: bool = False) -> list[Any]:
        """Tool-runner tools for `names` (every tool a model may use when None), recording into `ledger`. With
        `as_of`, a tool that takes a date and is called without one reads the investigation's date. The recall leaves
        out what MCP clients saved unless `include_client_saved`; the model never sees that argument."""
        wanted = [name for name in self.tools if name not in CODE_ONLY] if names is None else list(names)
        for name in wanted:
            if name in CODE_ONLY:
                raise ValueError(f"{name} is called by code once the citations are checked, never by a model")
            if name not in self.tools:
                raise ValueError(f"The domain server has no tool {name!r}")
        session = _Recording(self, ledger, trace, role, prompt_version, as_of, include_client_saved)
        # Strict schemas when the set fits the API's limits on strict tools; a larger set (the single agent gets every
        # tool) goes without, and the server still validates every call's arguments.
        shown = [_for_a_model(self.tools[name]) for name in wanted]
        strict = STRICT and fits_strict([tool.input_schema or {} for tool in shown])
        return [async_mcp_tool(tool, session, strict=strict) for tool in shown]  # type: ignore[arg-type]

    async def call_recorded(self, name: str, arguments: dict[str, Any], ledger: EvidenceLedger, trace: Trace, *,
                            role: str, prompt_version: str = "") -> CallToolResult:
        """A call made by code through the recording session: recorded in `ledger` and counted against the cap, as a
        model's call is."""
        return await _Recording(self, ledger, trace, role, prompt_version, None, False).call_tool(name, arguments)

    async def peek(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        """A call made by code, whose result no model reads: it is neither recorded nor counted."""
        return await self.client.call_tool(name, arguments)

    async def save(self, result: dict[str, Any], ledger: EvidenceLedger, run: dict[str, Any]) -> str:
        """Save a checked investigation as the agents' (`saved_by` agent), the one write: straight to Neo4j through
        `Memory`, which checks it again, never through the server's tool. Returns its IRI; raises what stopped it."""
        if self.memory is None:
            raise RuntimeError("There is no database to save the investigation to.")
        items = [item.model_dump() for item in ledger.items]
        saved = await asyncio.to_thread(self.memory.save_investigation, result, items, run, saved_by="agent")
        return saved["iri"]


async def _listed(client: Client) -> list[Tool]:
    tools: list[Tool] = []
    cursor = None
    while True:
        page = await client.list_tools(cursor=cursor)
        tools += page.tools
        cursor = page.next_cursor
        if not cursor:
            return tools


def _alone(group: BaseExceptionGroup) -> BaseException:
    """The one exception inside a group of groups, or the group when it holds more than one."""
    found: list[BaseException] = []

    def walk(error: BaseException) -> None:
        if isinstance(error, BaseExceptionGroup):
            for inner in error.exceptions:
                walk(inner)
        else:
            found.append(error)

    walk(group)
    return found[0] if len(found) == 1 else group


@asynccontextmanager
async def open_tools(server: Any = None, driver: Any = None) -> AsyncIterator[ToolBox]:
    """The domain server's tools, for as long as the block runs, and the save. `server` is for tests: an in-memory
    server (`build_server(...)`) instead of `phmsa-kg mcp serve` over stdio. `driver` is the Neo4j driver the save
    writes through: without either, one from the project's settings, closed when the block ends; with a `server` and
    no `driver`, nothing can be saved. An exception raised in the block comes out as itself, not inside the exception
    groups of the client's task groups."""
    try:
        with ExitStack() as stack:
            if server is None and driver is None:
                uri, user, password = config.neo4j_settings()
                driver = stack.enter_context(neo4j.GraphDatabase.driver(uri, auth=(user, password)))
            memory = Memory(GraphTools(driver)) if driver is not None else None
            async with Client(server_parameters() if server is None else server) as client:
                yield ToolBox(client, await _listed(client), memory)
    except BaseExceptionGroup as group:
        raise _alone(group) from None
