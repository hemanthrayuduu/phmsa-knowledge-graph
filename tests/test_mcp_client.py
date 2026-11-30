"""The agents' side of the domain server: every tool result is recorded in the ledger before any model sees it, the
calls stop at the investigation's cap, and the free-form `cypher` tool is a guarded read."""

import asyncio
import json
from datetime import date

import pytest
from anthropic.lib.tools import ToolError
from neo4j.time import Date
from test_mcp_server import ReadDriver, call, text_of

from phmsa_kg import config
from phmsa_kg.agents import mcp_client
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.ids import incident_iri, operator_iri, risk_iri
from phmsa_kg.llm.trace import Trace
from phmsa_kg.mcp_server import guards, memory
from phmsa_kg.mcp_server.cypher import CypherRefused, checked_cypher
from phmsa_kg.mcp_server.graph_tools import BUILD, RANK
from phmsa_kg.mcp_server.server import build_server

RANKED = {"iri": risk_iri("risk-test", date(2026, 8, 31), "hl", 7, "TX"), "as_of": "2026-08-31",
          "model_version": "risk-test", "rank": 1, "operator_id": 7, "operator": "A CO", "operator_iri": operator_iri(7),
          "score": 9.5, "top_factors": ["shrunk_sig_rate"], "miles": 120.0, "sig_count": 3, "sig_rate": 2.41,
          "enforcement_rate": 0.5}
ROWS = {BUILD: [{"id": "b-test"}], RANK: [RANKED]}
RANK_TX = {"state": "TX", "system": "hl"}


def in_memory(rows=None):
    return build_server(ReadDriver(ROWS if rows is None else rows))


def trace_in(tmp_path) -> Trace:
    return Trace("test-run", "investigation", build_id="b-test", traces_dir=tmp_path)


def test_every_tool_result_is_in_the_ledger_before_the_model_sees_it(tmp_path):
    ledger, trace = EvidenceLedger(), trace_in(tmp_path)
    seen = []

    async def go():
        async with mcp_client.open_tools(in_memory()) as box:
            tools = {tool.name: tool for tool in box.runner_tools(ledger, ["rank_operators", "find_operator"], trace)}
            assert all(tool.to_dict().get("strict") is True for tool in tools.values())
            for name, arguments in (("rank_operators", RANK_TX), ("find_operator", {"name": "acme"})):
                held = len(ledger.items)
                content = await tools[name].call(arguments)  # what the tool runner hands to the model
                assert len(ledger.items) == held + 1  # recorded, with its ID, by the time the model can read it
                (block,) = content
                seen.append(json.loads(block["text"]))
            with pytest.raises(ToolError):  # an error result is recorded too: see the test below
                await tools["rank_operators"].call({"state": "TX", "system": "zz"})

    asyncio.run(go())
    assert seen == [item.model_dump() for item in ledger.items[:2]] and len(ledger.items) == 3
    assert [item["evidence_id"] for item in seen] == ["E1", "E2"]
    assert seen[0]["values"]["units"][0]["operator_id"] == 7 and ledger.build_id == "b-test"
    steps = [json.loads(line) for line in trace.path.read_text().splitlines()]
    assert [(step["kind"], step["tool"]) for step in steps] == [("tool", "rank_operators"), ("tool", "find_operator"),
                                                               ("tool", "rank_operators")]
    assert steps[0]["result_bytes"] == len(json.dumps(seen[0]).encode()) or steps[0]["result_bytes"] > 0
    assert all(len(step["args_hash"]) == 16 for step in steps)
    assert "acme" not in trace.path.read_text() and "A CO" not in trace.path.read_text()  # no text in a trace


def test_a_server_error_is_recorded_and_the_model_sees_only_its_ledger_item(tmp_path):
    ledger = EvidenceLedger()

    async def go():
        async with mcp_client.open_tools(in_memory()) as box:
            (rank,) = box.runner_tools(ledger, ["rank_operators"], trace_in(tmp_path))
            with pytest.raises(ToolError) as failed:  # still an error to the runner
                await rank.call({"state": "TX", "system": "zz"})
            return failed.value

    error = asyncio.run(go())
    (item,) = ledger.items
    assert (item.evidence_id, item.tool, item.arguments["system"], item.sources) == ("E1", "rank_operators", "zz", [])
    assert set(item.values) == {"error"} and item.values["error"]
    assert [json.loads(block["text"]) for block in error.content] == [item.model_dump()]


def test_the_agents_recall_leaves_out_client_saves_and_the_model_cannot_ask_for_them(tmp_path):
    driver = ReadDriver({**ROWS, memory.RECALL: []})

    async def go():
        async with mcp_client.open_tools(build_server(driver)) as box:
            (recall,) = box.runner_tools(EvidenceLedger(), ["recall_investigations"], trace_in(tmp_path))
            assert "include_client_saved" not in recall.to_dict()["input_schema"]["properties"]
            await recall.call({"operator_id": 7})
            await recall.call({"operator_id": 7, "include_client_saved": True})  # the code's choice stands
            (asked,) = box.runner_tools(EvidenceLedger(), ["recall_investigations"], trace_in(tmp_path),
                                        include_client_saved=True)
            await asked.call({"operator_id": 7})

    asyncio.run(go())
    assert [params["everyone"] for query, params in driver.asked if query == memory.RECALL] == [False, False, True]


def test_the_model_never_gets_the_save_tool(tmp_path):
    async def go():
        async with mcp_client.open_tools(in_memory()) as box:
            every = [tool.name for tool in box.runner_tools(EvidenceLedger(), None, trace_in(tmp_path))]
            with pytest.raises(ValueError, match="save_investigation"):
                box.runner_tools(EvidenceLedger(), ["save_investigation"], trace_in(tmp_path))
            return every

    every = asyncio.run(go())
    assert "save_investigation" not in every
    assert {"cypher", "sparql", "recall_investigations", "rank_operators", "find_operator"} <= set(every)


def test_a_missing_as_of_is_the_investigations(tmp_path):
    ledger = EvidenceLedger()

    async def go():
        async with mcp_client.open_tools(in_memory()) as box:
            (rank,) = box.runner_tools(ledger, ["rank_operators"], trace_in(tmp_path), as_of=date(2021, 12, 31))
            await rank.call(RANK_TX)
            await rank.call({**RANK_TX, "as_of": "2020-12-31"})  # one the model gives is kept

    asyncio.run(go())
    assert [item.arguments["as_of"] for item in ledger.items] == ["2021-12-31", "2020-12-31"]


def test_tool_calls_stop_at_the_cap(tmp_path):
    ledger, trace = EvidenceLedger(), trace_in(tmp_path)

    async def go():
        async with mcp_client.open_tools(in_memory()) as box:
            (rank,) = box.runner_tools(ledger, ["rank_operators"], trace)
            for _ in range(mcp_client.MAX_TOOL_CALLS):
                await rank.call(RANK_TX)
            with pytest.raises(ToolError) as refused:
                await rank.call(RANK_TX)
            (find,) = box.runner_tools(ledger, ["find_operator"], trace)  # the cap is the investigation's
            with pytest.raises(ToolError):
                await find.call({"name": "acme"})
            (fresh,) = box.runner_tools(EvidenceLedger(), ["find_operator"], trace)  # a new investigation starts anew
            await fresh.call({"name": "acme"})
            return refused.value

    refused = asyncio.run(go())
    assert mcp_client.MAX_TOOL_CALLS == 40
    assert len(ledger.items) == 40 and ledger.items[-1].evidence_id == "E40"
    assert "40" in json.dumps(refused.content)


# --- the cypher tool ---------------------------------------------------------------------------------------------

def test_cypher_sources_come_only_from_iri_keys():
    query = "MATCH (o:Operator) RETURN o.iri AS operator_iri, o, 'made up' AS note, [o.iri] AS list_iri"
    rows = [{"operator_iri": operator_iri(1), "o": {"iri": operator_iri(2), "name": "A CO"}, "note": operator_iri(999),
             "list_iri": [operator_iri(3)], "iris": [operator_iri(4)]}]

    item = call(build_server(ReadDriver({query: rows})), "cypher", {"query": query}).structured_content

    assert item["sources"] == [operator_iri(1), operator_iri(2), operator_iri(3)]  # RETURN '…/id/x' mints none


def test_cypher_rows_become_evidence_with_iri_sources():
    query = ("MATCH (o:Operator)<-[:REPORTED_BY]-(i:Incident) RETURN o.iri AS operator_iri, i.iri AS incident_iri, "
             "i.date AS day")
    rows = [{"operator_iri": operator_iri(n), "incident_iri": incident_iri("hl", f"2010{n:04d}"),
             "day": Date(2010, 7, 25)} for n in range(60)]
    rows[0] |= {"kind_iri": config.ONT + "Incident", "note": "a made-up note", "nested": [{"iri": operator_iri(1000)}]}
    driver = ReadDriver({BUILD: [{"id": "b-test"}], query: rows})

    result = call(build_server(driver), "cypher", {"query": query})

    assert not result.is_error, text_of(result)
    item = result.structured_content
    assert item["tool"] == "cypher" and item["arguments"] == {"query": query} and item["build_id"] == "b-test"
    assert "evidence_id" not in item
    values = item["values"]
    assert len(values["rows"]) == guards.MAX_ROWS and values["truncated"] is True
    assert values["rows"][0]["day"] == "2010-07-25"  # a Neo4j date as ISO text
    assert all(source.startswith(config.ID) for source in item["sources"])  # an ontology term is no source
    assert item["sources"][:3] == [operator_iri(0), incident_iri("hl", "20100000"), operator_iri(1000)]
    assert len(item["sources"]) == guards.MAX_SOURCES
    assert driver.timeouts == [guards.TIMEOUT]  # one read transaction, with the timeout


def test_cypher_drops_vectors_and_keeps_to_the_size_limit():
    query = "MATCH (c:NarrativeChunk) RETURN c"
    rows = [{"c": {"iri": incident_iri("hl", "20100181") + f"/narrative/{n}", "text": "A made-up sentence. " * 60,
                   "embedding": [0.1] * 384}} for n in range(50)]

    item = call(build_server(ReadDriver({query: rows})), "cypher", {"query": query}).structured_content

    assert "embedding" not in json.dumps(item)
    assert len(json.dumps(item)) <= guards.MAX_RESULT_BYTES + 1000 and item["values"]["truncated"] is True


REFUSED = {
    "LOAD CSV": [
        "LOAD CSV FROM 'http://127.0.0.1:9/x.csv' AS row RETURN row",
        "load csv from 'http://127.0.0.1:9/x.csv' as row return row",
        "MATCH (n) WITH n LIMIT 1\nLOAD\n  CSV WITH HEADERS FROM 'http://127.0.0.1:9/x.csv' AS row RETURN row",
        "// a comment first\nLOAD CSV FROM 'http://127.0.0.1:9/x.csv' AS row RETURN row",
        "/* a comment first */ LOAD/* and between */CSV FROM 'file:///etc/hosts' AS row RETURN row",
        "MATCH (n) RETURN n // a comment that a carriage return ends\rLOAD CSV FROM 'http://127.0.0.1:9/x' AS r RETURN r",
        "MATCH (n) RETURN n // a line separator ends it too\u2028LOAD CSV FROM 'http://127.0.0.1:9/x' AS r RETURN r",
        "WITH 1 AS one LOAD\u00a0CSV FROM 'http://127.0.0.1:9/x' AS row RETURN row",
    ],
    "CALL": [
        "CALL apoc.load.json('http://127.0.0.1:9/x')",
        "call dbms.setConfigValue('db.logs.query.enabled', 'OFF')",
        "MATCH (n) CALL { WITH n RETURN 1 AS one } RETURN one",
        "MATCH (n) CALL (n) { RETURN 1 AS one } RETURN one",
        "CALL db.labels.evil()",
        "CALL `db.labels`()",
        "CALL db . labels . more()",
        "CALL\ngds.graph.project('g', '*', '*')",
    ],
    "write": [
        "CREATE (n:Check) RETURN n",
        "MATCH (n) SET n.x = 1",
        "MATCH (n) WITH n merge (m:X) RETURN m",
        "MATCH (n) DETACH DELETE n",
        "MATCH (n) REMOVE n.x RETURN n",
        "MATCH (n) FOREACH (x IN [1] | CREATE (:X))",
        "MATCH (n) DELETE n",
    ],
    "USE": ["USE neo4j MATCH (n) RETURN n", "MATCH (n) CALL { USE system RETURN 1 AS x } RETURN x"],
    "one statement": ["MATCH (n) RETURN n; MATCH (m) RETURN m", "RETURN 1;;"],
    "read": ["SHOW USERS", "TERMINATE TRANSACTIONS 'neo4j-transaction-1'", "EXPLAIN MATCH (n) RETURN n",
             "DROP INDEX narrative_chunks", "", "  // only a comment"],
    "plugin": ["RETURN gds.graph.project('g', 1, 2)", "MATCH (n) RETURN apoc.meta.cypher.type(n)"],
    "unclosed": ["MATCH (n) WHERE n.name = 'not closed RETURN n", "MATCH (n) /* not closed RETURN n",
                 "MATCH (n) RETURN n.`not closed"],
}
ALLOWED = [
    "MATCH (s:Section) WHERE s.title = 'LOAD CSV; CALL x; CREATE' RETURN s.iri // CREATE in a comment",
    'MATCH (s:Section) WHERE s.title <> "USE \\" SET" RETURN s.iri /* DELETE */',
    "CALL db.labels() YIELD label RETURN label",
    "call db.schema.visualization()",
    "CALL db.relationshipTypes",
    "MATCH (n:Incident) RETURN n.created_at, n.`odd name SET`;",
    "OPTIONAL MATCH (n:Operator) WHERE n.name STARTS WITH 'A' RETURN count(n) AS operators",
    "UNWIND [1, 2] AS x RETURN x",
    "match (o:Operator)\n  where o.operator_id = 7\nreturn o.name",
]


@pytest.mark.parametrize("why, query", [(why, query) for why, queries in REFUSED.items() for query in queries])
def test_cypher_refuses_load_csv_and_procedure_calls(why, query):
    driver = ReadDriver()

    result = call(build_server(driver), "cypher", {"query": query})

    assert result.is_error and "CypherRefused" in text_of(result), (why, query)
    assert driver.asked == []  # nothing reached the database
    with pytest.raises(CypherRefused):
        checked_cypher(query)


@pytest.mark.parametrize("query", ALLOWED)
def test_cypher_reads_what_is_only_a_read(query):
    driver = ReadDriver()

    result = call(build_server(driver), "cypher", {"query": query})

    assert not result.is_error, text_of(result)
    assert [asked for asked, _ in driver.asked if asked != BUILD] == [query]  # the query as written


def test_every_tool_at_once_stays_within_the_apis_strict_tool_limits(tmp_path):
    # the API refuses more than 20 strict tools, or more than 24 optional parameters across them, in one request;
    # the single agent is given every tool, so its set goes without strict schemas, and smaller sets keep them
    ledger, trace = EvidenceLedger(), trace_in(tmp_path)

    async def go():
        async with mcp_client.open_tools(in_memory()) as box:
            every = [tool.to_dict() for tool in box.runner_tools(ledger, None, trace)]
            some = [tool.to_dict() for tool in box.runner_tools(ledger, ["sparql", "find_operator"], trace)]
        return every, some

    every, some = asyncio.run(go())
    assert not mcp_client.fits_strict([tool["input_schema"] for tool in every])
    assert not any(tool.get("strict") for tool in every)
    assert all(tool.get("strict") is True for tool in some)
    assert mcp_client.fits_strict([{"properties": {"a": {}, "b": {}}, "required": ["a"]}] * 20)
    assert not mcp_client.fits_strict([{"properties": {"a": {}, "b": {}}, "required": []}] * 13)  # 26 optional
