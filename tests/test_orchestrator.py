"""The supervisor, the specialists and the writer, with stand-in clients: nothing here calls the network."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from anthropic.lib.tools import ToolError
from test_mcp_client import RANKED, in_memory

from phmsa_kg.agents import mcp_client, orchestrator, single, specialists, supervisor
from phmsa_kg.agents.brief import BriefDraft, RankedUnit, Reason, check_citations
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.agents.mcp_client import MAX_TOOL_CALLS
from phmsa_kg.agents.supervisor import MAX_STEPS, Plan, Step
from phmsa_kg.llm import spend

RANK_TX = {"state": "TX", "system": "hl", "k": 5}
QUESTION = "Which units first?"
SPECIALIST_OF = {"graph analyst": "graph_analyst", "rules expert": "rules_expert",
                 "compliance checker": "compliance_checker"}


def run(coroutine):
    return asyncio.run(coroutine)


def step(id, specialist="graph_analyst", depends_on=(), task="Look it up"):
    return {"id": id, "specialist": specialist, "task": task, "inputs": [{"name": "state", "value": "TX"}],
            "depends_on": list(depends_on)}


def plan_json(*steps) -> str:
    return json.dumps({"steps": list(steps)})


def draft_json(reason_text="2.41 significant incidents per 1,000 mile-years") -> str:
    reason = Reason(text=reason_text, evidence=["E1"])
    return BriefDraft(question=QUESTION, caveats=[], ranking=[
        RankedUnit(rank=1, operator=str(RANKED["operator_id"]), operator_name=RANKED["operator"], reasons=[reason],
                   rules_to_check=[])]).model_dump_json()


class FakeRunner:
    def __init__(self, client, kwargs):
        self.client, self.kwargs = client, kwargs
        self.tools = {tool.name: tool for tool in kwargs["tools"]}
        self.who = client.who(kwargs)

    def __aiter__(self):
        return self.turns()

    async def turns(self):
        usage = SimpleNamespace(input_tokens=1000, output_tokens=200)
        await self.client.start(self.who)
        for name, arguments in self.client.uses.get(self.who, []):
            yield SimpleNamespace(usage=usage, stop_reason="tool_use",
                                  content=[SimpleNamespace(type="tool_use", name=name, input=arguments)])
            try:
                (block,) = await self.tools[name].call(arguments)
            except ToolError as error:
                (block,) = error.content
            self.client.results.append(block["text"])
        self.client.ended.append(self.who)
        if self.who in self.client.cut_off:  # the loop's iteration cap ends it on a turn that still asks for a tool
            return
        yield SimpleNamespace(usage=usage, stop_reason="end_turn",
                              content=[SimpleNamespace(type="text", text=self.client.notes.get(self.who, "Notes."))])


class FakeClient:
    """Stands in for AsyncAnthropic. `replies` answer `messages.create` in turn (the plan, then the drafts); a
    specialist is told apart by its system prompt."""

    def __init__(self, replies, uses=None, notes=None, wait_for_each_other=False):
        self.replies = iter(replies)
        self.uses, self.notes = uses or {}, notes or {}
        self.create_calls, self.runner_calls = [], []
        self.started, self.ended, self.results = [], [], []
        self.gates = {}
        self.wait_for_each_other = wait_for_each_other
        self.beta = SimpleNamespace(messages=SimpleNamespace(tool_runner=self.tool_runner))
        self.messages = SimpleNamespace(create=self.create)

    def who(self, kwargs):
        text = kwargs["system"][0]["text"].lower()
        return next(key for key in SPECIALIST_OF.values() if key.replace("_", " ") in text.split(".")[0])

    async def start(self, who):
        self.started.append(who)
        if self.wait_for_each_other:  # a step that waits for the other one only passes when both run together
            self.gates.setdefault(who, asyncio.Event()).set()
            others = [key for key in SPECIALIST_OF.values() if key != who]
            for other in others:
                if other in self.uses_roles:
                    await asyncio.wait_for(self.gates.setdefault(other, asyncio.Event()).wait(), 2)

    uses_roles: tuple = ()
    cut_off: tuple = ()

    def tool_runner(self, **kwargs):
        self.runner_calls.append(kwargs)
        return FakeRunner(self, kwargs)

    async def create(self, **kwargs):
        self.create_calls.append(kwargs)
        stop_reason, text = next(self.replies)
        usage = SimpleNamespace(input_tokens=2000, output_tokens=500)
        return SimpleNamespace(usage=usage, stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)])


def reply(text):
    return "end_turn", text


@pytest.fixture(autouse=True)
def spend_log(tmp_path, monkeypatch):
    monkeypatch.setattr(spend, "USAGE_LOG", tmp_path / "llm-usage.jsonl")


def over_mcp(work):
    async def go():
        async with mcp_client.open_tools(in_memory()) as box:
            return await work(box)
    return run(go())


def investigate(client, **kwargs):
    ledger = kwargs.setdefault("ledger", EvidenceLedger())
    kwargs.setdefault("save", False)
    result = over_mcp(lambda box: orchestrator.run_investigation(QUESTION, client=client, tools=box, **kwargs))
    return result, ledger


def test_independent_steps_run_in_parallel():
    client = FakeClient([reply(plan_json(step("s1"), step("s2", "rules_expert"))), reply(draft_json())],
                        uses={"graph_analyst": [("rank_operators", RANK_TX)]}, wait_for_each_other=True)
    client.uses_roles = ("graph_analyst", "rules_expert")
    investigate(client, state="TX", system="hl")  # a sequential run would time out waiting for the other
    assert sorted(client.started[:2]) == ["graph_analyst", "rules_expert"]
    assert sorted(client.ended) == ["graph_analyst", "rules_expert"]


def test_dependent_steps_wait_and_receive_notes():
    plan = plan_json(step("s1"), step("s2", "rules_expert", ["s1"], task="Check the rules"))
    client = FakeClient([reply(plan), reply(draft_json())], uses={"graph_analyst": [("rank_operators", RANK_TX)]},
                        notes={"graph_analyst": "FIRST-STEP-NOTES E1"})
    investigate(client, state="TX", system="hl")
    assert client.started == ["graph_analyst", "rules_expert"] and client.ended == client.started
    first, second = (call["messages"][0]["content"] for call in client.runner_calls)
    assert "FIRST-STEP-NOTES" not in first
    assert "FIRST-STEP-NOTES" in second and "Check the rules" in second and "[s1]" in second


@pytest.mark.parametrize("bad", [
    {"steps": [step("s1", depends_on=["s2"]), step("s2", depends_on=["s1"])]},
    {"steps": [step("s1", depends_on=["nope"])]},
    {"steps": [step("s1"), step("s1")]},
    {"steps": [step(f"s{n}") for n in range(MAX_STEPS + 1)]},
    {"steps": []},
])
def test_validate_rejects_a_bad_plan(bad):
    steps = [Step(id=s["id"], specialist=s["specialist"], task=s["task"], inputs={}, depends_on=s["depends_on"])
             for s in bad["steps"]]
    with pytest.raises(supervisor.InvalidPlan):
        supervisor.validate(Plan(steps=steps))


def test_an_unknown_specialist_cannot_even_be_planned():
    client = FakeClient([reply(plan_json(step("s1", "web_searcher"))), reply(plan_json(step("s1", "web_searcher")))])
    with pytest.raises(single.AgentFailed):
        investigate(client)


def test_an_invalid_plan_is_returned_once_then_fails():
    cycle = plan_json(step("s1", depends_on=["s2"]), step("s2", depends_on=["s1"]))
    client = FakeClient([reply(cycle), reply(cycle), reply(cycle)])
    with pytest.raises(single.AgentFailed, match="plan"):
        investigate(client)
    assert len(client.create_calls) == 2 and client.runner_calls == []  # asked once more, then stopped
    assert "cycle" in json.dumps(client.create_calls[1]["messages"]) and "cycle" not in json.dumps(
        client.create_calls[0]["messages"])


def test_a_corrected_plan_is_used():
    cycle = plan_json(step("s1", depends_on=["s1"]))
    client = FakeClient([reply(cycle), reply(plan_json(step("s1"))), reply(draft_json())],
                        uses={"graph_analyst": [("rank_operators", RANK_TX)]})
    brief, _ = investigate(client, state="TX", system="hl")
    assert len(client.create_calls) == 3 and len(client.runner_calls) == 1 and brief.ranking


def test_the_supervisor_plans_at_high_effort_with_a_structured_output():
    client = FakeClient([reply(plan_json(step("s1"))), reply(draft_json())],
                        uses={"graph_analyst": [("rank_operators", RANK_TX)]})
    investigate(client, state="TX", system="hl")
    planning, writing = client.create_calls
    assert planning["output_config"]["effort"] == "high" and planning["output_config"]["format"]["type"] == "json_schema"
    assert writing["output_config"]["effort"] == "high"
    assert planning["model"] == "claude-haiku-5-5"
    for forbidden in ("temperature", "top_p", "top_k", "thinking"):
        assert forbidden not in planning and forbidden not in writing


EXPECTED_TOOLS = {
    "graph_analyst": ["rank_operators", "explain_score", "incident_rates", "incident_counts", "operator_communities",
                      "operator_community", "similar_operators", "operator_profile", "enforcement_history",
                      "find_operator", "search_narratives", "narrative_evidence", "recall_investigations", "cypher"],
    "rules_expert": ["sections_for_topic", "follow_references", "section_text", "cited_sections", "sparql"],
    "compliance_checker": ["check_significance", "section_text", "describe_record"]}


def test_each_specialist_holds_only_its_tools():
    assert specialists.TOOLS == EXPECTED_TOOLS
    plan = plan_json(step("s1"), step("s2", "rules_expert"), step("s3", "compliance_checker"))
    client = FakeClient([reply(plan), reply(draft_json())], uses={"graph_analyst": [("rank_operators", RANK_TX)]})
    investigate(client, state="TX", system="hl")
    held = {client.who(call): [tool.name for tool in call["tools"]] for call in client.runner_calls}
    assert held == EXPECTED_TOOLS
    for call in client.runner_calls:
        assert call["output_config"] == {"effort": "medium"} and call["max_iterations"] == 8
        assert "save_investigation" not in [tool.name for tool in call["tools"]]
        assert all(tool.to_dict().get("strict") is True for tool in call["tools"])


def test_the_supervisor_knows_each_specialists_tools_by_name():
    # without the tool names it wrote tasks as hand computations and Cypher, and the specialists followed them
    text = supervisor.prompt(supervisor.VERSION)
    sections = {name: text.index(f"- {name}:") for name in specialists.TOOLS}
    ordered = sorted(sections, key=sections.get)
    for number, name in enumerate(ordered):
        end = sections[ordered[number + 1]] if number + 1 < len(ordered) else text.index("How to plan:")
        held = text[sections[name]:end]
        assert all(f"{tool}" in held for tool in specialists.TOOLS[name]), name
    assert "name that tool in the task" in text and "not how to compute it" in text


def test_the_writer_sees_the_question_the_specialists_notes_and_the_ledger():
    # like the single agent's writer, which reads the investigator's notes; every claim is still checked against
    # the ledger, so a note can't carry an unsupported claim into the result
    client = FakeClient([reply(plan_json(step("s1"))), reply(draft_json())],
                        uses={"graph_analyst": [("rank_operators", RANK_TX)]},
                        notes={"graph_analyst": "SPECIALIST-NOTES"})
    _, ledger = investigate(client, state="TX", system="hl")
    (block,) = client.create_calls[-1]["messages"][0]["content"]
    assert "[s1, graph_analyst] SPECIALIST-NOTES" in block["text"]
    assert single._ledger_json(ledger) in block["text"] and ledger.items and QUESTION in block["text"]
    assert block["text"].index("SPECIALIST-NOTES") < block["text"].index(single._ledger_json(ledger))
    planner_input = json.dumps(client.create_calls[0]["messages"])
    assert "SPECIALIST-NOTES" not in planner_input


def test_the_answer_writer_sees_the_specialists_notes_too():
    from phmsa_kg.agents.brief import AnswerDraft, AnswerResult

    answer = AnswerDraft(question=QUESTION, claims=[], result=AnswerResult(kind="list", items=[], value=None),
                         caveats=[])
    client = FakeClient([reply(plan_json(step("s1"))), reply(answer.model_dump_json())],
                        uses={"graph_analyst": [("rank_operators", RANK_TX)]},
                        notes={"graph_analyst": "SPECIALIST-NOTES"})
    investigate(client)
    (block,) = client.create_calls[-1]["messages"][0]["content"]
    assert "[s1, graph_analyst] SPECIALIST-NOTES" in block["text"] and "Write the answer." in block["text"]


def test_the_caps_stop_a_looping_specialist():
    steps = [step(f"s{n}") for n in range(MAX_STEPS)]
    loop = [("rank_operators", RANK_TX)] * 8  # 8 specialists, 8 calls each: 64 against a cap of 40
    client = FakeClient([reply(plan_json(*steps)), reply(draft_json())], uses={"graph_analyst": loop})
    _, ledger = investigate(client, state="TX", system="hl")
    assert ledger.tool_calls == MAX_TOOL_CALLS == len(ledger.items)
    refused = [text for text in client.results if text.startswith("This investigation has used")]
    assert len(client.results) == 64 and len(refused) == 64 - MAX_TOOL_CALLS
    assert all(call["max_iterations"] == 8 for call in client.runner_calls)
    assert [item.evidence_id for item in ledger.items] == [f"E{n}" for n in range(1, MAX_TOOL_CALLS + 1)]


def test_a_failing_specialist_ends_the_investigation_and_stops_the_rest(monkeypatch):
    plan = plan_json(step("s1"), step("s2", "rules_expert"))
    client = FakeClient([reply(plan), reply(draft_json())])
    original = specialists.run_step

    async def failing(step, *args, **kwargs):
        if step.id == "s1":
            raise single.AgentFailed("s1 stopped")
        return await original(step, *args, **kwargs)

    monkeypatch.setattr(specialists, "run_step", failing)
    with pytest.raises(single.AgentFailed, match="s1 stopped"):
        investigate(client, state="TX", system="hl")
    assert len(client.create_calls) == 1  # no writer


def test_a_multi_agent_brief_is_checked_and_saved(monkeypatch):
    saved = []

    async def save(self, result, ledger, run):
        saved.append((result, [item.model_dump() for item in ledger.items], run))
        return "https://example.org/id/investigation/test-1"

    monkeypatch.setattr(mcp_client.ToolBox, "save", save)
    good = "2.41 significant incidents per 1,000 mile-years"
    client = FakeClient([reply(plan_json(step("s1"))), reply(draft_json("2.5 significant incidents")),
                         reply(draft_json("3.7 significant incidents")), reply(draft_json(good))],
                        uses={"graph_analyst": [("rank_operators", RANK_TX)]})
    brief, ledger = investigate(client, state="TX", system="hl", save=True)
    assert len(client.create_calls) == 3  # plan, draft, one revision
    assert "rank 1 reason" in json.dumps(client.create_calls[2]["messages"])
    assert brief.investigation == "https://example.org/id/investigation/test-1"
    assert brief.ranking[0].reasons == [] and len(brief.removed_claims) == 1  # what still failed is stripped
    assert check_citations(BriefDraft(**brief.model_dump(exclude={"removed_claims", "investigation", "as_of",
                                                                   "build_id"})), ledger) == []
    ((result, items, run),) = saved
    assert run["setup"] == "multi" and run["model"] == "claude-haiku-5-5"
    assert items == [item.model_dump() for item in ledger.items] and result["question"] == QUESTION
    assert supervisor.VERSION in run["prompt_versions"] and "graph-analyst-v1" in run["prompt_versions"]


def test_a_multi_agent_answer_for_any_question():
    from phmsa_kg.agents.brief import AnswerDraft, AnswerResult, Claim
    claim = Claim(text="A CO ranks first in TX hazardous liquid with a score of 9.5", evidence=["E1"])
    answer = AnswerDraft(question=QUESTION, claims=[claim], result=AnswerResult(kind="ranking", items=["A CO"],
                                                                                    value=None), caveats=[])
    client = FakeClient([reply(plan_json(step("s1"))), reply(answer.model_dump_json())],
                        uses={"graph_analyst": [("rank_operators", RANK_TX)]})
    result, _ = investigate(client)
    assert result.claims == [claim] and result.as_of == "2026-08-31" and result.removed_claims == []


def test_the_single_setup_is_the_single_agent(monkeypatch):
    async def fake_answer(question, as_of=None, client=None, tools=None, ledger=None, run_id=None, save=True):
        return ("single", question)

    monkeypatch.setattr(single, "answer", fake_answer)
    assert run(orchestrator.run_investigation("Q?", setup="single", client=object(), tools=object())) == (
        "single", "Q?")
    with pytest.raises(ValueError):
        run(orchestrator.run_investigation("Q?", setup="triple"))


def test_a_spent_budget_stops_before_any_client_or_server(tmp_path, monkeypatch):
    spend.USAGE_LOG.write_text(json.dumps({"cost": 25.01}) + "\n")
    monkeypatch.setattr(orchestrator, "open_tools", lambda *a, **k: pytest.fail("no server"))
    monkeypatch.setattr(orchestrator, "make_async_client", lambda: pytest.fail("no client"))
    with pytest.raises(spend.BudgetExceeded):
        run(orchestrator.run_investigation(QUESTION))


def test_the_commands_take_a_setup_and_default_to_multi(monkeypatch):
    from phmsa_kg import cli

    chosen = []
    monkeypatch.setattr(cli, "brief_command", lambda args: chosen.append(args.setup) or 0)
    monkeypatch.setattr(cli, "investigate_command", lambda args: chosen.append(args.setup) or 0)
    for argv in (["brief", "--state", "tx", "--system", "hl"], ["investigate", "Which?"],
                 ["brief", "--state", "tx", "--system", "hl", "--setup", "single"]):
        cli.main(argv)
    assert chosen == ["multi", "multi", "single"]


def test_the_multi_setup_goes_to_the_orchestrator(monkeypatch):
    from phmsa_kg import cli

    seen = []

    async def fake(question, setup="multi", as_of=None, client=None, **kwargs):
        seen.append((question, kwargs.get("state"), kwargs.get("system")))
        raise single.AgentFailed("stop")

    monkeypatch.setattr(orchestrator, "run_investigation", fake)
    assert cli.brief_command(SimpleNamespace(state="TX", system="hl", setup="multi", judge=False)) == 1
    assert cli.investigate_command(SimpleNamespace(question="Which?", as_of=None, setup="multi")) == 1
    assert [row[1:] for row in seen] == [("TX", "hl"), (None, None)]


@pytest.mark.llm
def test_multi_agent_brief_end_to_end(monkeypatch):
    neo4j = pytest.importorskip("neo4j")
    from phmsa_kg import config
    monkeypatch.delenv("PHMSA_KG_CACHE_DIR")  # the live test spends from the real, shared log
    monkeypatch.setattr(spend, "USAGE_LOG", config.cache_dir() / "llm-usage.jsonl")
    from phmsa_kg.llm.trace import new_run_id

    client = single.make_async_client()
    if not client.auth_headers:
        pytest.skip("no Anthropic credentials (set ANTHROPIC_API_KEY in the environment or .env)")
    uri, user, password = config.neo4j_settings()
    try:
        driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))
        driver.verify_connectivity()
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        pytest.skip(f"Neo4j is not reachable: {exc}")
    with driver:
        with driver.session() as session:
            ranked = session.run("MATCH (a:RiskAssessment {state: 'TX', system: 'hl'}) RETURN count(a) AS n"
                                 ).single()["n"]
        if not ranked:
            pytest.skip("Neo4j holds no saved ranking for TX hl (run phmsa-kg backtest, then rank --save)")
        ledger = EvidenceLedger()
        before = spend.spent()
        brief = run(orchestrator.run_investigation(
            single.default_question("TX", "hl"), client=client, state="TX", system="hl", ledger=ledger,
            run_id=f"test-{new_run_id()}"))
        cost = spend.spent() - before
        try:
            assert brief.investigation and "/investigation/test-" in brief.investigation
        finally:
            with driver.session() as session:
                session.run("MATCH (i:Investigation) WHERE i.iri = $iri DETACH DELETE i",
                            iri=brief.investigation).consume()
    assert len(brief.ranking) >= 3 and check_citations(brief, ledger) == []
    assert cost < 0.15


def test_the_supervisor_is_told_the_state_and_system():
    client = FakeClient([reply(plan_json(step("s1"))), reply(draft_json())],
                        uses={"graph_analyst": [("rank_operators", RANK_TX)]})
    investigate(client, state="tx", system="HL")
    content = client.create_calls[0]["messages"][0]["content"]
    assert "State: TX. System: hl" in content


def test_a_brief_is_ranked_by_code_when_the_plan_never_ranks():
    client = FakeClient([reply(plan_json(step("s1", "rules_expert"))), reply(draft_json())])
    brief, ledger = investigate(client, state="TX", system="hl")
    ranked = [item for item in ledger.items if item.tool == "rank_operators"]
    assert len(ranked) == 1 and ranked[0].arguments["state"] == "TX" and ledger.tool_calls == len(ledger.items)
    assert brief.ranking[0].reasons and brief.removed_claims == []


def test_a_ranking_already_in_the_ledger_is_not_made_again():
    client = FakeClient([reply(plan_json(step("s1"))), reply(draft_json())],
                        uses={"graph_analyst": [("rank_operators", RANK_TX)]})
    _, ledger = investigate(client, state="TX", system="hl")
    assert [item.tool for item in ledger.items].count("rank_operators") == 1


def test_cancelling_a_wave_cancels_every_specialist(monkeypatch):
    started, cancelled = [], []

    async def slow(step, *args, **kwargs):
        started.append(step.id)
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append(step.id)
            raise

    monkeypatch.setattr(specialists, "run_step", slow)
    plan = Plan(steps=[Step(id="s1", specialist="graph_analyst", task="t"),
                       Step(id="s2", specialist="rules_expert", task="t")])

    async def go():
        outer = asyncio.ensure_future(orchestrator.run_plan(plan, None, None, EvidenceLedger(), None))
        while len(started) < 2:
            await asyncio.sleep(0)
        outer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await outer
        assert cancelled == ["s1", "s2"]
        assert not [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]

    run(go())


def test_budget_exceeded_wins_over_other_failures_and_all_are_retrieved(monkeypatch):
    async def failing(step, *args, **kwargs):
        if step.id == "s3":
            raise single.BudgetExceeded("spent")
        raise single.AgentFailed(f"{step.id} stopped")

    monkeypatch.setattr(specialists, "run_step", failing)
    steps = [Step(id=f"s{n}", specialist="graph_analyst", task="t") for n in (1, 2, 3)]
    with pytest.raises(single.BudgetExceeded):
        run(orchestrator.run_plan(Plan(steps=steps), None, None, EvidenceLedger(), None))
    with pytest.raises(single.AgentFailed, match="s1 stopped"):
        run(orchestrator.run_plan(Plan(steps=steps[:2]), None, None, EvidenceLedger(), None))


def test_a_step_that_hits_its_iteration_cap_says_so():
    client = FakeClient([reply(plan_json(step("s1"), step("s2", depends_on=["s1"]))), reply(draft_json())],
                        uses={"graph_analyst": [("rank_operators", RANK_TX)]})
    client.cut_off = ("graph_analyst",)
    notes = over_mcp(lambda box: orchestrator.run_plan(
        supervisor.Plan.model_validate(json.loads(plan_json(step("s1")).replace('"inputs": [{"name": "state", "value": "TX"}]', '"inputs": {}'))),
        box, client, EvidenceLedger(), single.Trace("r", "p")))
    assert notes["s1"] == "no notes: the step reached its iteration cap"


def test_a_repeated_input_name_is_an_invalid_plan_sent_back_once():
    twice = step("s1")
    twice["inputs"] = [{"name": "state", "value": "TX"}, {"name": "state", "value": "OK"}]
    client = FakeClient([reply(plan_json(twice)), reply(plan_json(step("s1"))), reply(draft_json())],
                        uses={"graph_analyst": [("rank_operators", RANK_TX)]})
    investigate(client, state="TX", system="hl")
    assert "state" in json.dumps(client.create_calls[1]["messages"]) and "twice" in json.dumps(
        client.create_calls[1]["messages"])


def test_both_setups_use_writer_v3():
    assert single.WRITER == "writer-v3"
    assert "work from the evidence ledger alone" in single.prompt("writer-v3")
    assert single.prompt("writer-v2")
