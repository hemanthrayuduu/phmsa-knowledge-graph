"""Saved investigations: the agent layer's one write, made by code after the citation check, and recalled with the
build each was made on."""

import asyncio
import json

import pytest
import yaml
from test_brief import RANK_TX, FakeClient, drafted, ranked_unit
from test_mcp_client import RANKED, ROWS
from test_mcp_server import ReadDriver, StubResult, call, text_of

from phmsa_kg import config
from phmsa_kg.agents import mcp_client, single
from phmsa_kg.agents.brief import Reason
from phmsa_kg.ids import build_iri, incident_iri, investigation_iri, operator_iri, run_iri
from phmsa_kg.load.neo4j_loader import load, relink_investigations, to_rows
from phmsa_kg.mcp_server import memory
from phmsa_kg.mcp_server.graph_tools import BUILD, GraphTools
from phmsa_kg.mcp_server.server import build_server

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())
PROPERTIES = {"iri", "question", "setup", "as_of", "build_id", "created_at", "brief_json", "ledger_json", "operators",
              "sources", "prov_generated_at", "prov_was_generated_by", "prov_used", "model", "prompt_versions"}


class WriteDriver(ReadDriver):
    """ReadDriver that also takes write transactions, keeping what each one ran. `events` is shared with the test."""

    def __init__(self, rows=None, events=None):
        super().__init__(rows)
        self.events = events if events is not None else []
        self.written: list[tuple[str, dict]] = []

    def execute_write(self, work):
        self.events.append("write")
        self._reading, self._writing = True, True  # ReadDriver.run checks `_reading`
        try:
            return work(self)
        finally:
            self._reading, self._writing = False, False

    def run(self, query, *args, **kwargs):
        if getattr(self, "_writing", False):
            self.written.append((query, kwargs))
            return StubResult([{"iri": kwargs.get("iri")}])
        return super().run(query, *args, **kwargs)


def test_save_runs_one_write_after_the_check(monkeypatch, tmp_path):
    monkeypatch.setattr(single.spend, "USAGE_LOG", tmp_path / "llm-usage.jsonl")
    events: list[str] = []
    checking = single.check_citations

    def check(*args):
        events.append("check")
        return checking(*args)

    monkeypatch.setattr(single, "check_citations", check)
    driver = WriteDriver(ROWS, events)
    good = ranked_unit([Reason(text="A score of 9.5", evidence=["E1"])])
    client = FakeClient([drafted(good)], uses=[("rank_operators", RANK_TX)])

    async def go():
        async with mcp_client.open_tools(build_server(driver)) as box:
            return await single.run_brief("Which units first?", "TX", "hl", client=client, tools=box,
                                          run_id="test-save-once")

    brief = asyncio.run(go())

    assert events == ["check", "write"]  # one write, after the check
    ((query, params),) = driver.written
    assert query == memory.SAVE and "Investigation" in query
    iri = investigation_iri("test-save-once")
    assert brief.investigation == iri == params["iri"] and iri.startswith(config.ID + "investigation/test-")
    properties = params["properties"]
    assert set(properties) == PROPERTIES and properties["iri"] == iri
    assert properties["prov_was_generated_by"] == run_iri("test-save-once")
    assert properties["prov_used"] == build_iri("b-test") and properties["build_id"] == "b-test"
    assert properties["prov_generated_at"] == properties["created_at"] and properties["setup"] == "single"
    assert properties["model"] == "claude-haiku-5-5"
    assert properties["prompt_versions"] == ["investigator-v2", "writer-v2"]
    assert params["operators"] == properties["operators"] == [operator_iri(7)]
    assert params["sources"] == properties["sources"] == [RANKED["iri"]]
    assert json.loads(properties["brief_json"])["ranking"][0]["operator"] == "7"
    assert [item["evidence_id"] for item in json.loads(properties["ledger_json"])] == ["E1"]
    assert all(isinstance(value, (str, list)) for value in properties.values())  # all storable as Neo4j properties


def test_save_refuses_what_it_cannot_name():
    driver = WriteDriver()
    result = {"question": "q", "as_of": "2026-08-31", "build_id": "b-test", "claims": []}
    for arguments in ({"result": result, "ledger": [], "run": {"run_id": "../x", "setup": "single"}},
                      {"result": result, "ledger": [], "run": {"run_id": "test-a", "setup": "other"}},
                      {"result": {"as_of": "2026-08-31"}, "ledger": [], "run": {"run_id": "test-a", "setup": "single"}}):
        outcome = call(build_server(driver), "save_investigation", arguments)
        assert outcome.is_error, arguments
    assert driver.written == []


def test_recall_says_when_the_build_differs():
    saved = [{"iri": investigation_iri("test-new"), "question": "Which units first?", "setup": "single",
              "as_of": "2026-08-31", "build_id": "b-now", "created_at": "2026-11-15T10:00:00+00:00",
              "brief_json": json.dumps({"question": "Which units first?", "ranking": []})},
             {"iri": investigation_iri("test-old"), "question": "Which units first?", "setup": "multi",
              "as_of": "2026-08-31", "build_id": "b-before", "created_at": "2026-11-01T10:00:00+00:00",
              "brief_json": json.dumps({"question": "Which units first?", "ranking": []})}]
    driver = ReadDriver({BUILD: [{"id": "b-now"}], memory.RECALL: saved})

    result = call(build_server(driver), "recall_investigations", {"operator_id": 7})

    assert not result.is_error, text_of(result)
    item = result.structured_content
    found = item["values"]["investigations"]
    assert [(row["iri"], row["earlier_build"]) for row in found] == [(saved[0]["iri"], False), (saved[1]["iri"], True)]
    assert found[0]["result"] == {"question": "Which units first?", "ranking": []}
    assert item["values"]["loaded_build"] == "b-now" and item["sources"] == [row["iri"] for row in saved]
    ((_, params),) = [asked for asked in driver.asked if asked[0] == memory.RECALL]
    assert params == {"operator": operator_iri(7), "k": 5}
    assert driver.timeouts == [10]  # a read transaction


# --- in Neo4j ----------------------------------------------------------------------------------------------------

def _save(driver, run_id: str) -> str:
    marshall = incident_iri("hl", "20100181")
    ledger = [{"evidence_id": "E1", "tool": "operator_profile", "arguments": {}, "build_id": "b-test", "values": {},
               "sources": [operator_iri(11169), marshall, config.ID + "incident/hl/missing"],
               "retrieved_at": "2026-11-15T00:00:00+00:00"}]
    result = {"question": "What about Marshall?", "as_of": "2026-08-31", "build_id": "b-test",
              "claims": [{"text": "A made-up claim", "evidence": ["E1"]}]}
    return memory.Memory(GraphTools(driver)).save_investigation(
        result, ledger, {"run_id": run_id, "setup": "single", "model": "claude-haiku-5-5", "prompt_versions": []})["iri"]


def _counts(driver) -> tuple[dict, dict]:
    with driver.session() as session:
        labels = {row["label"]: row["n"] for row in session.run(
            "MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS n")}
        kinds = {row["kind"]: row["n"] for row in session.run(
            "MATCH ()-[r]->() RETURN type(r) AS kind, count(*) AS n")}
    return labels, kinds


def _links(driver, iri: str) -> set[tuple[str, str]]:
    with driver.session() as session:
        return {(row["kind"], row["to"]) for row in session.run(
            "MATCH (:Investigation {iri: $iri})-[r]->(n) RETURN type(r) AS kind, n.iri AS to", iri=iri)}


def _delete(driver, iri: str) -> None:
    with driver.session() as session:
        session.run("MATCH (i:Investigation {iri: $iri}) DETACH DELETE i", iri=iri).consume()


@pytest.mark.neo4j
def test_save_writes_only_an_investigation_and_its_links(neo4j_driver, tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    labels, kinds = _counts(neo4j_driver)
    iri = _save(neo4j_driver, "test-only-links")
    try:
        after_labels, after_kinds = _counts(neo4j_driver)
        assert after_labels == {**labels, "Investigation": labels.get("Investigation", 0) + 1}
        assert after_kinds == {**kinds, "ABOUT": kinds.get("ABOUT", 0) + 1, "CITES": kinds.get("CITES", 0) + 2}
        with neo4j_driver.session() as session:
            (keys,) = session.run("MATCH (i:Investigation {iri: $iri}) RETURN keys(i) AS keys", iri=iri).value()
        assert set(keys) == PROPERTIES
        marshall = incident_iri("hl", "20100181")
        assert _links(neo4j_driver, iri) == {("ABOUT", operator_iri(11169)), ("CITES", operator_iri(11169)),
                                             ("CITES", marshall)}  # a source the graph doesn't hold gets no link
    finally:
        _delete(neo4j_driver, iri)


@pytest.mark.neo4j
def test_investigations_keep_their_links_through_a_rebuild(neo4j_driver, tiny_facts):
    from phmsa_kg import build

    loaded, message = build._load_neo4j(tiny_facts, {}, "test-build-1")
    assert loaded, message
    iri = _save(neo4j_driver, "test-rebuild")
    try:
        links = _links(neo4j_driver, iri)
        assert len(links) == 3
        loaded, message = build._load_neo4j(tiny_facts, {}, "test-build-2")  # deletes every node the links reached
        assert loaded, message
        assert _links(neo4j_driver, iri) == links
        with neo4j_driver.session() as session:  # links made twice are still one each
            session.run("MATCH (i:Investigation {iri: $iri})-[r]->() DELETE r", iri=iri).consume()
        assert relink_investigations(neo4j_driver) >= 1 and relink_investigations(neo4j_driver) >= 1
        assert _links(neo4j_driver, iri) == links
        with neo4j_driver.session() as session:
            assert session.run("MATCH (:Investigation {iri: $iri})-[r]->() RETURN count(r) AS n", iri=iri
                               ).single()["n"] == 3
    finally:
        _delete(neo4j_driver, iri)
