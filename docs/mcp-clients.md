# Connecting Claude Desktop to the three servers

The project has three MCP servers. All of them speak stdio, are started by the client, and open no port of their own. None of them takes a password on its command line, and Claude Desktop's config holds none: each launcher reads `.env` itself.

| Server | Command | What it is |
|---|---|---|
| Domain tools | `phmsa-kg mcp serve` | this project's graph, rule, significance, narrative, record, SPARQL and Cypher tools, and saved investigations; every result is an evidence item |
| Neo4j | `phmsa-kg mcp neo4j` | the official Neo4j MCP server (`neo4j-mcp-server`), run read-only |
| GraphDB | `phmsa-kg mcp graphdb` | a small stdio proxy to GraphDB's own `/mcp` endpoint, logged in as the read-only user `phmsa-reader` |

## Setup

1. `make setup`, then `make up` (Neo4j, and GraphDB when `secrets/graphdb.license` exists), then `make build`. Put the passwords in `.env` (it is gitignored): `NEO4J_PASSWORD`, and for GraphDB `GRAPHDB_READER_PASSWORD`.
2. `make neo4j-mcp` installs the official Neo4j server, pinned to one version, into its own `.venv-neo4j-mcp`. This and the Neo4j plugins (GDS and APOC, downloaded when the container starts) are the only downloads of the setup. The server's `get-schema` needs APOC's `meta` procedures, and refuses to start without them.
3. Open Claude Desktop's config file (Settings, Developer, Edit Config; on macOS it is `claude_desktop_config.json` in `~/Library/Application Support/Claude/`). It is never committed. Add the entries below, with `/path/to/phmsa-knowledge-graph` replaced by the absolute path of your checkout, then restart Claude Desktop.

```json
{
  "mcpServers": {
    "phmsa-domain": {
      "command": "/path/to/phmsa-knowledge-graph/.venv/bin/phmsa-kg",
      "args": ["mcp", "serve"]
    },
    "phmsa-neo4j": {
      "command": "/path/to/phmsa-knowledge-graph/.venv/bin/phmsa-kg",
      "args": ["mcp", "neo4j"]
    },
    "phmsa-graphdb": {
      "command": "/path/to/phmsa-knowledge-graph/.venv/bin/phmsa-kg",
      "args": ["mcp", "graphdb"]
    }
  }
}
```

The GraphDB entry needs the license key, so leave it out without one: the domain server's `sparql` tool answers over rdflib instead.

## How each launcher keeps its secret out of the config

- `phmsa-kg mcp neo4j` starts `.venv-neo4j-mcp/bin/neo4j-mcp-server` with a small environment of its own: `NEO4J_MCP_URI`, `NEO4J_MCP_USERNAME`, `NEO4J_MCP_PASSWORD` (from `.env`), `NEO4J_MCP_DATABASE`, `NEO4J_MCP_READ_ONLY=true` and `NEO4J_MCP_TELEMETRY=false`. Nothing else of the parent environment, an API key included, is passed on.
- `phmsa-kg mcp graphdb` reads `GRAPHDB_READER_PASSWORD` from `.env` and sends it only as a login header on its HTTP requests to `127.0.0.1:7200/mcp`. Messages pass through unchanged, so Claude Desktop sees GraphDB's own tools.

## What the servers can't reach

PHMSA's own significance flag is an answer key. It is in no Neo4j node, and in the `answer-key` graph, which GraphDB never receives. The domain tools never read it.

## Checking that each server is read-only

- **Neo4j.** The launcher sets `NEO4J_MCP_READ_ONLY=true`, so the server never registers `write-cypher`. Ask Claude Desktop to list the tools of `phmsa-neo4j`: it should show `get-schema`, `read-cypher` and `list-gds-procedures` only. Then ask it to run `CREATE (n:Check) RETURN n` through `read-cypher`: the server refuses it, and `MATCH (n:Check) RETURN count(n)` stays 0. `pytest -m neo4j tests/test_mcp_clients.py` runs the same check.
- **GraphDB.** The proxy logs in as `phmsa-reader`, which holds read access to the repository and nothing else. Ask Claude Desktop to run `INSERT DATA { <urn:x:a> <urn:x:b> <urn:x:c> }` through `phmsa-graphdb`: GraphDB refuses it (401 or 403), and `ASK { <urn:x:a> ?p ?o }` stays false.
- **Domain tools.** Every tool runs a read transaction. `save_investigation` is the one write, and it writes `Investigation` nodes and their relationships only. It checks the result's claims again against the ledger it is given and saves nothing when one fails, never overwrites a saved investigation, and marks every save it makes `saved_by: client` (the project's agents save straight to Neo4j as `agent`). `recall_investigations` leaves client saves out unless `include_client_saved` is true. The `sparql` tool accepts only SELECT, ASK, CONSTRUCT and DESCRIBE, with no `SERVICE`, no `FROM`, no unbounded property path and at most 50 rows. The `cypher` tool runs one read statement in a read transaction, at most 50 rows, and refuses `LOAD CSV`, `USE`, every write clause, the apoc and gds plugins, and every `CALL` but `db.labels`, `db.relationshipTypes`, `db.propertyKeys` and `db.schema.visualization`; it reads the query with its comments and strings taken out. The project's agents use this server only, never the official Neo4j server.

## A known limit: LOAD CSV over http

The official Neo4j server's `read-cypher` tool runs any read-only Cypher. Neo4j loads only the plugin procedures this
project uses, so no procedure can fetch a URL or read a file, and `LOAD CSV` may not read files. But Neo4j 5
Community has no setting that turns off `LOAD CSV` over `http` or `https`, so a `read-cypher` call can make the
database fetch a web address. A model that read instructions planted in some text could be led to send data out in
such an address. The project's own agents never use this server: they work through the domain server, which runs no
free-form Cypher. Connect the official Neo4j server only when you want to explore the graph yourself, and watch what
it is asked to run.

