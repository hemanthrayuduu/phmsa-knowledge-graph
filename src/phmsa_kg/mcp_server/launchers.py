"""The commands MCP clients start for the two other servers: `phmsa-kg mcp neo4j` (the official Neo4j server, read-only)
and `phmsa-kg mcp graphdb` (a stdio proxy to GraphDB's `/mcp` endpoint, as the read-only user).

Both read their passwords from `.env` (or the environment), so no client config holds one and no password is ever an
argument on a command line."""

from __future__ import annotations

import base64
import os
import sys

from phmsa_kg import config

GRAPHDB_READER = "phmsa-reader"  # the same read-only user as load/graphdb.READER, named here to keep the import light
NEO4J_MCP_BINARY = config.ROOT / ".venv-neo4j-mcp" / "bin" / "neo4j-mcp-server"
GRAPHDB_MCP_PATH = "/mcp"


class LauncherError(Exception):
    """A server can't be started, and why."""


def neo4j_command() -> tuple[list[str], dict[str, str]]:
    """The official server's argv and its environment. It is read-only by the server's own setting, so `write-cypher`
    is never registered; the password is in the environment only; telemetry is off (the only outbound connection is to
    the Claude API); and nothing else of this process's environment, an API key included, goes along."""
    if not NEO4J_MCP_BINARY.exists():
        raise LauncherError("The official Neo4j MCP server isn't installed: run `make neo4j-mcp`.")
    uri, user, password = config.neo4j_settings()
    if not password:
        raise LauncherError("Set NEO4J_PASSWORD in .env first.")
    env = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR", "LANG") if key in os.environ}
    env |= {"NEO4J_MCP_URI": uri, "NEO4J_MCP_USERNAME": user, "NEO4J_MCP_PASSWORD": password,
            "NEO4J_MCP_DATABASE": "neo4j", "NEO4J_MCP_READ_ONLY": "true", "NEO4J_MCP_TELEMETRY": "false"}
    return [str(NEO4J_MCP_BINARY)], env


def mcp_neo4j_command() -> int:
    """Replace this process with the official Neo4j server (stdio). Returns only on an error."""
    try:
        argv, env = neo4j_command()
    except LauncherError as problem:
        print(problem, file=sys.stderr)
        return 1
    os.execve(argv[0], argv, env)
    return 1  # not reached


def graphdb_proxy(url: str | None = None) -> None:
    """Forward MCP between stdio and GraphDB's `/mcp` endpoint, as the read-only user. Messages pass through whole, so
    GraphDB's own tools are the ones the client sees. The reader's password comes from `.env`, and goes in a header
    of the HTTP requests only."""
    import anyio
    from mcp.client.streamable_http import streamable_http_client
    from mcp.server.stdio import stdio_server
    from mcp.shared._httpx_utils import create_mcp_http_client
    from mcp.shared.message import SessionMessage

    base, _, reader_password = config.graphdb_settings()
    if not reader_password:
        raise LauncherError("Set GRAPHDB_READER_PASSWORD in .env first (make up sets GraphDB up).")
    login = base64.b64encode(f"{GRAPHDB_READER}:{reader_password}".encode()).decode()
    http = create_mcp_http_client(headers={"Authorization": f"Basic {login}"})

    async def pump(source, sink) -> None:
        async with sink:
            async for message in source:
                if not isinstance(message, SessionMessage):  # a transport error, not a message: report it, keep going
                    print(f"GraphDB proxy: {type(message).__name__}", file=sys.stderr)
                    continue
                await sink.send(message)

    async def run() -> None:
        endpoint = url or base + GRAPHDB_MCP_PATH
        async with (http, stdio_server() as (from_client, to_client),
                    streamable_http_client(endpoint, http_client=http) as (from_graphdb, to_graphdb),
                    anyio.create_task_group() as group):
            group.start_soon(pump, from_client, to_graphdb)
            group.start_soon(pump, from_graphdb, to_client)

    anyio.run(run)


def mcp_graphdb_command() -> int:
    """Run the proxy until the client closes stdin. Returns 1 when it can't start."""
    try:
        graphdb_proxy()
    except LauncherError as problem:
        print(problem, file=sys.stderr)
        return 1
    return 0
