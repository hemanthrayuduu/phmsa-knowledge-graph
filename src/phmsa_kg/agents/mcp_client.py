"""The agents' side of the domain MCP server: the tools a model gets, with the evidence ledger in front of every one.

`open_tools()` starts the domain server (`phmsa-kg mcp serve`) over stdio. The agents never use the official Neo4j
server: its `read-cypher` can run `LOAD CSV` over http, which Neo4j 5 Community can't switch off (`docs/mcp-clients.md`).
Free-form Cypher goes through the domain server's own guarded `cypher` tool.

`ToolBox.runner_tools` turns the server's tools into tool-runner tools with the SDK's `async_mcp_tool`, over a session
that records: each call goes to the server, the evidence item that comes back is recorded in the ledger and given its
evidence ID, and the ledger item is what the tool returns. So a model only ever reads what the ledger holds. An error
result (scrubbed by the server) carries no evidence and is passed on as an error. Every call is traced by its name,
the hash of its arguments and the size of its result, and an investigation stops at `MAX_TOOL_CALLS`.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

from anthropic.lib.tools.mcp import async_mcp_tool
from mcp import Client, StdioServerParameters
from mcp.types import CallToolResult, TextContent, Tool
from pydantic import ValidationError

from phmsa_kg import config
from phmsa_kg.agents.ledger import UNKNOWN, EvidenceLedger
from phmsa_kg.llm.trace import Trace

MAX_TOOL_CALLS = 40  # per investigation: past it, every tool returns an error result
STRICT = True  # strict tool schemas, with tool_choice auto
CODE_ONLY = frozenset({"save_investigation"})  # the code saves an investigation; no model is given the tool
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


class _Recording:
    """The session `async_mcp_tool` calls: it sends each call on to the server and records what comes back."""

    def __init__(self, box: ToolBox, ledger: EvidenceLedger, trace: Trace, role: str, prompt_version: str,
                 as_of: date | None):
        self.box, self.ledger, self.trace = box, ledger, trace
        self.role, self.prompt_version, self.as_of = role, prompt_version, as_of

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None, **_: Any) -> CallToolResult:
        arguments = dict(arguments or {})
        if self.as_of is not None and "as_of" in self.box.parameters(name) and "as_of" not in arguments:
            arguments["as_of"] = self.as_of.isoformat()  # the investigation's date, when the model gives none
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
        if result.is_error:
            return result
        try:
            item = self.ledger.record(result.structured_content or {})
        except ValidationError:
            return _error(f"{name} returned no evidence item, so its result was not used.")
        if self.trace.build_id == UNKNOWN:
            self.trace.build_id = item.build_id
        text = item.model_dump_json()
        return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=item.model_dump())


class ToolBox:
    """The domain server's tools, for the tool runner."""

    def __init__(self, client: Client, tools: Sequence[Tool]):
        self.client = client
        self.tools = {tool.name: tool for tool in tools}

    def parameters(self, name: str) -> set[str]:
        return set((self.tools[name].input_schema or {}).get("properties", {}))

    def runner_tools(self, ledger: EvidenceLedger, names: Sequence[str] | None, trace: Trace, *,
                     role: str = "investigator", prompt_version: str = "", as_of: date | None = None) -> list[Any]:
        """Tool-runner tools for `names` (every tool a model may use when None), recording into `ledger`. With
        `as_of`, a tool that takes a date and is called without one reads the investigation's date."""
        wanted = [name for name in self.tools if name not in CODE_ONLY] if names is None else list(names)
        for name in wanted:
            if name in CODE_ONLY:
                raise ValueError(f"{name} is called by code once the citations are checked, never by a model")
            if name not in self.tools:
                raise ValueError(f"The domain server has no tool {name!r}")
        session = _Recording(self, ledger, trace, role, prompt_version, as_of)
        return [async_mcp_tool(self.tools[name], session, strict=STRICT) for name in wanted]  # type: ignore[arg-type]

    async def peek(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        """A call made by code, whose result no model reads: it is neither recorded nor counted."""
        return await self.client.call_tool(name, arguments)

    async def save(self, result: dict[str, Any], ledger: EvidenceLedger, run: dict[str, Any]) -> str:
        """Save a checked investigation, the one write. Returns its IRI; raises RuntimeError with the server's
        (scrubbed) message when the save fails."""
        saved = await self.client.call_tool("save_investigation", {
            "result": result, "ledger": [item.model_dump() for item in ledger.items], "run": run})
        if saved.is_error or not saved.structured_content:
            raise RuntimeError(f"The investigation wasn't saved: {_text(saved)}")
        return str(saved.structured_content["iri"])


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
async def open_tools(server: Any = None) -> AsyncIterator[ToolBox]:
    """The domain server's tools, for as long as the block runs. `server` is for tests: an in-memory server
    (`build_server(...)`) instead of `phmsa-kg mcp serve` over stdio. An exception raised in the block comes out as
    itself, not inside the exception groups of the client's task groups."""
    try:
        async with Client(server_parameters() if server is None else server) as client:
            yield ToolBox(client, await _listed(client))
    except BaseExceptionGroup as group:
        raise _alone(group) from None
