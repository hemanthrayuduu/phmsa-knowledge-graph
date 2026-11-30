"""The launchers for the official Neo4j server and for GraphDB's /mcp endpoint, and the setup page for MCP clients."""

import asyncio
import base64
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

from phmsa_kg import config
from phmsa_kg.mcp_server import launchers

SECRET = "s3cret-pass-word"


def test_neo4j_launcher_sets_read_only_and_keeps_the_password_out_of_argv(monkeypatch, tmp_path):
    binary = tmp_path / "bin" / "neo4j-mcp-server"
    binary.parent.mkdir()
    binary.write_text("")
    monkeypatch.setattr(launchers, "NEO4J_MCP_BINARY", binary)
    monkeypatch.setenv("NEO4J_PASSWORD", SECRET)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-not-for-this-server")
    argv, env = launchers.neo4j_command()
    assert argv == [str(binary)] and SECRET not in " ".join(argv)
    assert env["NEO4J_MCP_READ_ONLY"] == "true" and env["NEO4J_MCP_PASSWORD"] == SECRET
    assert env["NEO4J_MCP_URI"] == config.NEO4J_URI and env["NEO4J_MCP_USERNAME"] == "neo4j"
    assert env["NEO4J_MCP_TELEMETRY"] == "false"  # the only outbound connection is to the Claude API
    assert "ANTHROPIC_API_KEY" not in env and "NEO4J_PASSWORD" not in env


def test_neo4j_launcher_says_how_to_install_the_server(monkeypatch, tmp_path):
    monkeypatch.setattr(launchers, "NEO4J_MCP_BINARY", tmp_path / "missing")
    with pytest.raises(launchers.LauncherError, match="make neo4j-mcp"):
        launchers.neo4j_command()


@pytest.mark.neo4j
def test_the_official_server_refuses_writes(neo4j_driver):
    pytest.importorskip("mcp")
    if not launchers.NEO4J_MCP_BINARY.exists():
        pytest.skip("no .venv-neo4j-mcp (make neo4j-mcp)")
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    argv, env = launchers.neo4j_command()

    async def session():
        async with Client(StdioServerParameters(command=argv[0], args=argv[1:], env=env)) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            refused = await client.call_tool("read-cypher", {"query": "CREATE (n:Intruder {x: 1}) RETURN n"})
            schema = await client.call_tool("get-schema", {})
            return names, refused, schema

    names, refused, schema = asyncio.run(session())
    assert "read-cypher" in names and "write-cypher" not in names
    assert refused.is_error
    with neo4j_driver.session() as db:
        assert db.run("MATCH (n:Intruder) RETURN count(n) AS n").single()["n"] == 0
    assert not schema.is_error


# GraphDB's /mcp endpoint, stood in for by a local MCP server over HTTP that wants the reader's login

def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def stand_in_graphdb():
    import uvicorn
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("graphdb-stand-in")

    @server.tool()
    def sparql_query(query: str) -> str:
        """A stand-in for one of GraphDB's own tools."""
        return f"ran: {query}"

    seen: list[str | None] = []
    wanted = "Basic " + base64.b64encode(f"{launchers.GRAPHDB_READER}:{SECRET}".encode()).decode()
    inner = server.streamable_http_app(host="127.0.0.1")

    async def app(scope, receive, send):
        if scope["type"] == "http":
            seen.append(dict(scope["headers"]).get(b"authorization", b"").decode() or None)
            if seen[-1] != wanted:
                await send({"type": "http.response.start", "status": 401, "headers": []})
                await send({"type": "http.response.body", "body": b"login required"})
                return
        await inner(scope, receive, send)

    port = _free_port()
    http = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=http.run, daemon=True)
    thread.start()
    for _ in range(100):
        if http.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp", seen, wanted
    http.should_exit = True
    thread.join(5)


def test_graphdb_proxy_forwards_mcp_over_stdio_as_the_reader(stand_in_graphdb):
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    url, seen, wanted = stand_in_graphdb
    argv = [sys.executable, "-c",
            f"from phmsa_kg.mcp_server.launchers import graphdb_proxy; graphdb_proxy({url!r})"]
    assert SECRET not in " ".join(argv)

    async def session():
        params = StdioServerParameters(command=argv[0], args=argv[1:], env={"GRAPHDB_READER_PASSWORD": SECRET})
        async with Client(params) as client:
            tools = [tool.name for tool in (await client.list_tools()).tools]
            answer = await client.call_tool("sparql_query", {"query": "ASK {}"})
            return tools, answer

    tools, answer = asyncio.run(session())
    assert tools == ["sparql_query"] and "ran: ASK {}" in str(answer.content)
    assert seen and set(seen) == {wanted}  # every request carried the reader's login


def test_graphdb_proxy_without_a_password_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.delenv("GRAPHDB_READER_PASSWORD", raising=False)
    with pytest.raises(launchers.LauncherError, match="GRAPHDB_READER_PASSWORD"):
        launchers.graphdb_proxy("http://127.0.0.1:9/mcp")


@pytest.mark.graphdb
def test_graphdb_mcp_answers_the_reader_and_refuses_updates(graphdb):
    """Runs in Task 18, with a licensed GraphDB: its own tools through the proxy, as the read-only user."""
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    async def session():
        params = StdioServerParameters(command=str(Path(sys.executable).parent / "phmsa-kg"), args=["mcp", "graphdb"],
                                       env={"GRAPHDB_READER_PASSWORD": config.graphdb_settings()[2]})
        async with Client(params) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert tools
            for name in tools:
                assert "update" not in name.lower() or name.lower().startswith("get")
            repository = {"repositoryId": config.GRAPHDB_REPOSITORY}
            answer = await client.call_tool("sparql_query", {"query": "ASK { ?s ?p ?o }", **repository})
            assert not answer.is_error
            update = await client.call_tool("sparql_query", {"query": "INSERT DATA { <urn:a> <urn:b> <urn:c> }",
                                                             **repository})
            assert update.is_error  # the reader's tool takes a query, never an update

    asyncio.run(session())


def test_the_client_setup_page_has_no_secret_and_no_local_path():
    page = Path(config.ROOT / "docs" / "mcp-clients.md").read_text()
    assert "/path/to/phmsa-knowledge-graph" in page
    for name in ("phmsa-kg mcp serve", "phmsa-kg mcp neo4j", "phmsa-kg mcp graphdb"):
        assert name in page or name.replace("phmsa-kg ", "") in page
    assert "/Users/" not in page and "PASSWORD=" not in page and '"env"' not in page
    assert "NEO4J_MCP_READ_ONLY" in page and "write-cypher" in page


@pytest.mark.neo4j
def test_cypher_cannot_load_a_url_or_a_file(neo4j_driver):
    """Neo4j loads only the plugin procedures the project uses, so even a read-only query can't make the database
    fetch a URL or read a file (apoc.load.* isn't loaded); APOC's schema procedures and GDS still are."""
    from neo4j.exceptions import ClientError

    with neo4j_driver.session() as session:
        for call in ("CALL apoc.load.json('http://127.0.0.1:9/x') YIELD value RETURN value",
                     "CALL apoc.load.json('file:///etc/hosts') YIELD value RETURN value"):
            with pytest.raises(ClientError) as refused:
                session.execute_read(lambda tx, q=call: tx.run(q).data())
            assert "no procedure" in str(refused.value).lower() or "not found" in str(refused.value).lower()
        assert session.execute_read(lambda tx: tx.run("CALL apoc.meta.schema() YIELD value RETURN value").single())
        assert session.execute_read(lambda tx: tx.run("RETURN gds.version() AS v").single()["v"])
        with pytest.raises(ClientError) as refused:  # LOAD CSV may not read files at all
            session.execute_read(lambda tx: tx.run("LOAD CSV FROM 'file:///x.csv' AS row RETURN row").data())
        assert "file" in str(refused.value).lower()
