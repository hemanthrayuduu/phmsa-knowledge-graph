"""Saved investigations: the agent layer's one write, made by code after the citation check, and recalled with the
build each was made on."""

import asyncio
import json

import pytest
import yaml
from test_brief import RANK_TX, FakeClient, drafted, ledger_with_e1, ranked_unit, unit
from test_mcp_client import RANKED, ROWS
from test_mcp_server import ReadDriver, StubResult, call, text_of

from phmsa_kg import config
from phmsa_kg.agents import mcp_client, single
from phmsa_kg.agents.brief import Answer, AnswerResult, Brief, Claim, Reason
from phmsa_kg.ids import build_iri, incident_iri, investigation_iri, operator_iri, run_iri
from phmsa_kg.load.neo4j_loader import load, relink_investigations, to_rows
from phmsa_kg.mcp_server import memory
from phmsa_kg.mcp_server.graph_tools import BUILD, GraphTools
from phmsa_kg.mcp_server.server import build_server

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())
PROPERTIES = {"iri", "question", "setup", "as_of", "build_id", "created_at", "brief_json", "ledger_json", "operators",
              "sources", "prov_generated_at", "prov_was_generated_by", "prov_used", "model", "prompt_versions", "saved_by"}
SAVED_BUILD = "all-20261116T024007Z"  # a build ID as the build writes them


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
    driver = WriteDriver({**ROWS, BUILD: [{"id": SAVED_BUILD}]}, events)
    good = ranked_unit([Reason(text="A score of 9.5", evidence=["E1"])])
    client = FakeClient([drafted(good)], uses=[("rank_operators", RANK_TX)])

    async def go():  # the code saves straight to the database, not through the server's tool
        async with mcp_client.open_tools(build_server(driver), driver=driver) as box:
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
    assert properties["prov_used"] == build_iri(SAVED_BUILD) and properties["build_id"] == SAVED_BUILD
    assert properties["prov_generated_at"] == properties["created_at"] and properties["setup"] == "single"
    assert properties["saved_by"] == "agent"
    assert properties["model"] == "claude-haiku-5-5"
    assert properties["prompt_versions"] == ["investigator-v2", "writer-v3"]
    assert params["operators"] == properties["operators"] == [operator_iri(7)]
    assert params["sources"] == properties["sources"] == [RANKED["iri"]]
    assert json.loads(properties["brief_json"])["ranking"][0]["operator"] == "7"
    assert [item["evidence_id"] for item in json.loads(properties["ledger_json"])] == ["E1"]
    assert all(isinstance(value, (str, list)) for value in properties.values())  # all storable as Neo4j properties


def checked_answer(build_id: str = SAVED_BUILD) -> dict:
    """An answer whose one claim its ledger (`ledger_with_e1`) backs."""
    return Answer(question="q", claims=[Claim(text="31 incidents", evidence=["E1"])],
                  result=AnswerResult(kind="number", items=[], value=31), caveats=[], as_of="2026-08-31",
                  build_id=build_id).model_dump(exclude={"investigation"})


def ledger_items() -> list[dict]:
    return [item.model_dump() for item in ledger_with_e1().items]


def test_save_refuses_what_it_cannot_name():
    driver = WriteDriver()
    run = {"run_id": "test-a", "setup": "single"}
    for arguments in ({"result": checked_answer(), "ledger": ledger_items(), "run": {"run_id": "../x", "setup": "single"}},
                      {"result": checked_answer(), "ledger": ledger_items(), "run": {"run_id": "test-a", "setup": "other"}},
                      {"result": {"as_of": "2026-08-31"}, "ledger": [], "run": run},
                      *({"result": checked_answer(build), "ledger": ledger_items(), "run": run}
                        for build in ("b-test", "../x", f"{SAVED_BUILD}/../y", "unknown", f"slice-{SAVED_BUILD}"))):
        outcome = call(build_server(driver), "save_investigation", arguments)
        assert outcome.is_error and "InvestigationRefused" in text_of(outcome), arguments
    assert driver.written == []
    assert not call(build_server(driver), "save_investigation",
                    {"result": checked_answer(), "ledger": ledger_items(), "run": run}).is_error


def test_a_client_cannot_save_an_unchecked_investigation_and_its_save_is_marked_client():
    driver = WriteDriver()
    run = {"run_id": "test-client", "setup": "single", "saved_by": "agent"}  # a client can't set saved_by

    def brief(reason: Reason) -> dict:
        return Brief(question="q", ranking=[unit([reason])], caveats=[], as_of="2026-08-31",
                     build_id=SAVED_BUILD).model_dump(exclude={"investigation"})

    for fabricated in (brief(Reason(text="2.41 significant incidents", evidence=["E9"])),  # E9: not in its ledger
                       brief(Reason(text="2.5 significant incidents", evidence=["E1"]))):  # E1 holds 2.4137
        outcome = call(build_server(driver), "save_investigation",
                       {"result": fabricated, "ledger": ledger_items(), "run": run})
        assert outcome.is_error and "InvestigationRefused" in text_of(outcome)
        assert "significant incidents" not in text_of(outcome)  # the refusal names the claims, without their text
    assert driver.written == []
    checked = brief(Reason(text="2.41 significant incidents", evidence=["E1"]))
    outcome = call(build_server(driver), "save_investigation", {"result": checked, "ledger": ledger_items(), "run": run})
    assert not outcome.is_error, text_of(outcome)
    ((_, params),) = driver.written
    assert params["properties"]["saved_by"] == "client"


def test_links_of_reads_only_ascii_operator_ids():
    result = {"ranking": [{"operator": "7"}, {"operator": "\u00b2"}, {"operator": "\u0663"}]}  # 7, a superscript 2, an Arabic-Indic 3
    assert memory.links_of(result, []) == ([operator_iri(7)], [])


def test_recall_says_when_the_build_differs():
    saved = [{"iri": investigation_iri("test-new"), "question": "Which units first?", "setup": "single",
              "as_of": "2026-08-31", "build_id": "b-now", "created_at": "2026-11-15T10:00:00+00:00",
              "brief_json": json.dumps({"question": "Which units first?", "ranking": []}), "saved_by": "agent"},
             {"iri": investigation_iri("test-old"), "question": "Which units first?", "setup": "multi",
              "as_of": "2026-08-31", "build_id": "b-before", "created_at": "2026-11-01T10:00:00+00:00",
              "brief_json": json.dumps({"question": "Which units first?", "ranking": []}), "saved_by": "client"}]
    driver = ReadDriver({BUILD: [{"id": "b-now"}], memory.RECALL: saved})

    result = call(build_server(driver), "recall_investigations", {"operator_id": 7})

    assert not result.is_error, text_of(result)
    item = result.structured_content
    found = item["values"]["investigations"]
    assert [(row["iri"], row["earlier_build"], row["saved_by"]) for row in found] == [
        (saved[0]["iri"], False, "agent"), (saved[1]["iri"], True, "client")]
    assert found[0]["result"] == {"question": "Which units first?", "ranking": []}
    assert item["values"]["loaded_build"] == "b-now" and item["sources"] == [row["iri"] for row in saved]
    ((_, params),) = [asked for asked in driver.asked if asked[0] == memory.RECALL]
    assert params == {"operator": operator_iri(7), "k": 5, "everyone": False}  # client saves left out by default
    assert driver.timeouts == [10]  # a read transaction
    call(build_server(driver), "recall_investigations", {"operator_id": 7, "include_client_saved": True})
    assert [asked[1]["everyone"] for asked in driver.asked if asked[0] == memory.RECALL] == [False, True]


# --- in Neo4j ----------------------------------------------------------------------------------------------------

def test_the_list_of_saved_investigations_names_each_and_reads_no_result():
    listed = [{"iri": "i1", "question": "Which first?", "setup": "multi", "created_at": "2026-12-01T00:00:00+00:00"}]
    driver = ReadDriver({memory.LISTED: listed, BUILD: [{"id": SAVED_BUILD}]})
    assert memory.Memory(GraphTools(driver)).listed() == listed
    assert "brief_json" not in memory.LISTED and "ledger_json" not in memory.LISTED


def test_one_saved_investigation_opens_with_its_result_and_ledger():
    row = {"iri": "i1", "question": "Which first?", "setup": "multi", "as_of": "2026-08-31", "build_id": "earlier",
           "created_at": "2026-12-01T00:00:00+00:00", "saved_by": "agent", "brief_json": json.dumps(checked_answer()),
           "ledger_json": json.dumps(ledger_items())}
    opened = memory.Memory(GraphTools(ReadDriver({memory.OPENED: [row], BUILD: [{"id": SAVED_BUILD}]}))).opened("i1")
    assert opened["result"] == checked_answer() and opened["ledger"] == ledger_items()
    assert opened["earlier_build"] is True and "brief_json" not in opened
    nothing = memory.Memory(GraphTools(ReadDriver({memory.OPENED: [], BUILD: [{"id": SAVED_BUILD}]})))
    assert nothing.opened("i1") is None


def _save(driver, run_id: str, question: str = "What about Marshall?", saved_by: str = "agent") -> str:
    marshall = incident_iri("hl", "20100181")
    ledger = [{"evidence_id": "E1", "tool": "operator_profile", "arguments": {}, "build_id": SAVED_BUILD, "values": {},
               "sources": [operator_iri(11169), marshall, config.ID + "incident/hl/missing"],
               "retrieved_at": "2026-11-15T00:00:00+00:00"}]
    result = Answer(question=question, claims=[Claim(text="A made-up claim", evidence=["E1"])],
                    result=AnswerResult(kind="list", items=[], value=None), caveats=[], as_of="2026-08-31",
                    build_id=SAVED_BUILD).model_dump(exclude={"investigation"})
    return memory.Memory(GraphTools(driver)).save_investigation(
        result, ledger, {"run_id": run_id, "setup": "single", "model": "claude-haiku-5-5", "prompt_versions": []},
        saved_by=saved_by)["iri"]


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


@pytest.mark.neo4j
def test_a_saved_investigation_is_never_overwritten(neo4j_driver, tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    iri = _save(neo4j_driver, "test-twice", question="The first question")
    try:
        with pytest.raises(memory.InvestigationRefused, match="already"):
            _save(neo4j_driver, "test-twice", question="A second question")
        with neo4j_driver.session() as session:
            rows = session.run("MATCH (i:Investigation {iri: $iri}) RETURN i.question AS q", iri=iri).data()
        assert rows == [{"q": "The first question"}]
        assert len(_links(neo4j_driver, iri)) == 3
    finally:
        _delete(neo4j_driver, iri)


@pytest.mark.neo4j
def test_recall_leaves_out_client_saves_unless_asked(neo4j_driver, tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    ours, theirs = _save(neo4j_driver, "test-by-agent"), _save(neo4j_driver, "test-by-client", saved_by="client")
    try:
        recall = memory.Memory(GraphTools(neo4j_driver)).recall_investigations
        assert [(row["iri"], row["saved_by"]) for row in recall(11169).values["investigations"]] == [(ours, "agent")]
        everyone = recall(11169, include_client_saved=True).values["investigations"]
        assert sorted((row["iri"], row["saved_by"]) for row in everyone) == sorted([(ours, "agent"), (theirs, "client")])
    finally:
        _delete(neo4j_driver, ours)
        _delete(neo4j_driver, theirs)


@pytest.mark.neo4j
def test_load_makes_investigation_iri_unique_and_relinking_never_scans_every_node(neo4j_driver, tiny_facts):
    from phmsa_kg.load.neo4j_loader import RELINK_CITES

    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    with neo4j_driver.session() as session:
        constraints = session.run("SHOW CONSTRAINTS YIELD name, labelsOrTypes, properties, type "
                                  "WHERE 'Investigation' IN labelsOrTypes RETURN properties, type").data()
        assert {"properties": ["iri"], "type": "UNIQUENESS"} in constraints
        plan = session.run("EXPLAIN " + RELINK_CITES.format(label="Operator")).consume().plan
    operators = []

    def walk(node):
        operators.append(node["operatorType"])
        for child in node.get("children", []):
            walk(child)

    walk(plan)
    assert not any("AllNodesScan" in name for name in operators), operators


@pytest.mark.neo4j
def test_the_list_is_the_newest_of_each_question_and_setup_newest_first_without_client_saves(neo4j_driver, tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    saved = [_save(neo4j_driver, "test-list-1", "Which first?"), _save(neo4j_driver, "test-list-2", "Which first?"),
             _save(neo4j_driver, "test-list-3", "Another?"), _save(neo4j_driver, "test-list-4", "A client's?", "client")]
    with neo4j_driver.session() as session:
        for day, iri in zip((1, 3, 2, 4), saved, strict=True):
            session.run("MATCH (i:Investigation {iri: $iri}) SET i.created_at = $at", iri=iri,
                        at=f"2026-12-0{day}T00:00:00+00:00").consume()
    try:
        listed = memory.Memory(GraphTools(neo4j_driver)).listed()
        assert [row["iri"] for row in listed] == [saved[1], saved[2]]
    finally:
        for iri in saved:
            _delete(neo4j_driver, iri)
