import json
from types import SimpleNamespace

import pytest

from phmsa_kg.agents import single
from phmsa_kg.agents.brief import BriefDraft, RankedUnit, Reason, RuleToCheck, check_citations, strip_failing
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.ids import operator_iri
from phmsa_kg.llm import spend

SOURCE = "https://hemanthrayuduu.github.io/phmsa-knowledge-graph/id/cfr/49/195.573"


def ledger_with_e1() -> EvidenceLedger:
    """E1 is an operator's profile, E2 the ranking whose top two units are operator 1 (A CO) and operator 2 (B CO)."""
    ledger = EvidenceLedger("test-build")
    ledger.record("operator_profile", {"operator_id": 1}, {"sig_rate": 2.4137, "incidents": 31}, [SOURCE])
    units = [{"rank": rank, "operator_id": rank, "operator": f"{name} CO", "operator_iri": operator_iri(rank),
              "score": 9.0 - rank} for rank, name in ((1, "A"), (2, "B"))]
    ledger.record("rank_operators", {"state": "TX", "system": "hl", "k": 2},
                  {"state": "TX", "system": "hl", "as_of": "2026-08-31", "units": units}, [operator_iri(1)])
    return ledger


def unit(reasons: list[Reason] | None = None, rules: list[RuleToCheck] | None = None, rank: int = 1,
         operator: str = "1", name: str = "A CO") -> RankedUnit:
    return RankedUnit(rank=rank, operator=operator, operator_name=name, reasons=reasons or [],
                      rules_to_check=rules or [])


def draft(reasons: list[Reason], rules: list[RuleToCheck] | None = None) -> BriefDraft:
    return BriefDraft(question="Which units first?", ranking=[unit(reasons, rules)], caveats=[])


def test_check_citations():
    brief = draft(
        [Reason(text="2.41 significant incidents per 1,000 mile-years", evidence=["E1"]),
         Reason(text="2.5 significant incidents per 1,000 mile-years", evidence=["E1"]),
         Reason(text="31 incidents", evidence=["E9"]),
         Reason(text="31 incidents", evidence=[]),
         Reason(text="The operator runs 193.7 miles of pipe", evidence=["E1"]),
         Reason(text="Alleged violation of 195.404 in 31 cases", evidence=["E1"]),
         Reason(text="Alleged violation of 195.573 in 31 cases", evidence=["E1"]),
         Reason(text="Alleged violation of 49 CFR 195.573(b)(1) in 31 cases", evidence=["E1"])],
        [RuleToCheck(section="195.452", why="alleged in past cases", evidence=["E1"]),
         RuleToCheck(section="195.573", why="alleged in past cases", evidence=["E1"])])
    failures = check_citations(brief, ledger_with_e1())
    assert len(failures) == 6
    assert "rank 1 reason 2" in failures[0] and "2.5" in failures[0]
    assert "rank 1 reason 3" in failures[1] and "E9" in failures[1]
    assert "rank 1 reason 4" in failures[2]
    assert "rank 1 reason 5" in failures[3] and "193.7" in failures[3]  # a section-looking figure stays a figure
    assert "rank 1 reason 6" in failures[4] and "195.404" in failures[4]  # a section the evidence doesn't name
    assert "rank 1 rule 1" in failures[5] and "195.452" in failures[5]


def test_a_long_decimal_claim_against_a_large_value_is_no_match_not_a_crash():
    ledger = EvidenceLedger("test-build")
    ledger.record("operator_profile", {"operator_id": 1}, {"miles": 10**30, "incidents": 31}, [SOURCE])
    ledger.record("rank_operators", {}, {"units": [{"rank": 1, "operator_id": 1, "operator": "A CO"}]}, [])
    brief = draft([Reason(text="It runs 1.123456789 miles", evidence=["E1"]),  # 10**30 can't carry 9 decimal places
                   Reason(text="It has 31 incidents", evidence=["E1"])])
    failures = check_citations(brief, ledger)
    assert len(failures) == 1 and "rank 1 reason 1" in failures[0] and "1.123456789" in failures[0]


def test_a_unit_must_match_the_ranking_in_the_ledger():
    ledger = ledger_with_e1()
    right_by_iri = unit(operator=operator_iri(2), rank=2, name="b  co")  # the IRI works, and so does a recased name
    invented = unit(operator="999", name="NEVER RANKED INC")
    wrong_rank = unit(operator="1", name="A CO", rank=2)
    wrong_name = unit(operator="1", name="Z CO")
    for wrong, why in ((invented, "999"), (wrong_rank, "at rank 1, not 2"), (wrong_name, "Z CO")):
        failures = check_citations(BriefDraft(question="q", ranking=[wrong], caveats=[]), ledger)
        assert len(failures) == 1 and failures[0].startswith(f"rank {wrong.rank} unit ") and why in failures[0]
    assert check_citations(BriefDraft(question="q", ranking=[unit(), right_by_iri], caveats=[]), ledger) == []


def test_a_unit_without_any_ranking_in_the_ledger_fails():
    ledger = EvidenceLedger("test-build")
    ledger.record("operator_profile", {"operator_id": 1}, {"incidents": 31}, [SOURCE])
    failures = check_citations(BriefDraft(question="q", ranking=[unit()], caveats=[]), ledger)
    assert len(failures) == 1 and "rank_operators" in failures[0]


def test_ranks_must_be_unique():
    twice = BriefDraft(question="q", ranking=[unit(), unit()], caveats=[])  # both match the ledger's first unit
    failures = check_citations(twice, ledger_with_e1())
    assert len(failures) == 2 and all(line.startswith("rank 1 unit ") and "used by 2 units" in line
                                      for line in failures)


def test_strip_failing_removes_a_unit_whose_header_fails():
    ledger = ledger_with_e1()
    good = Reason(text="2.41 significant incidents", evidence=["E1"])
    brief = BriefDraft(question="q", caveats=[], ranking=[
        unit([good]), unit([good], rank=2, operator="999", name="NEVER RANKED INC")])
    failures = check_citations(brief, ledger)
    stripped = strip_failing(brief, failures, as_of="2026-08-31", build_id="test-build")
    assert [(u.rank, u.operator) for u in stripped.ranking] == [(1, "1")]
    assert len(stripped.removed_claims) == 1 and "NEVER RANKED INC" in stripped.removed_claims[0]


def test_strip_failing_moves_claims():
    ledger = ledger_with_e1()
    brief = draft([Reason(text="2.41 significant incidents", evidence=["E1"]),
                   Reason(text="2.5 significant incidents", evidence=["E1"])])
    failures = check_citations(brief, ledger)
    stripped = strip_failing(brief, failures, as_of="2026-08-31", build_id="test-build")
    assert [reason.text for reason in stripped.ranking[0].reasons] == ["2.41 significant incidents"]
    assert len(stripped.removed_claims) == 1 and "2.5 significant incidents" in stripped.removed_claims[0]
    assert (stripped.as_of, stripped.build_id) == ("2026-08-31", "test-build")


def test_budget_guard(tmp_path, monkeypatch):
    log = tmp_path / "llm-usage.jsonl"
    log.write_text("\n".join(json.dumps({"cost": cost}) for cost in (10.0, 15.01)) + "\n")
    monkeypatch.setattr(spend, "USAGE_LOG", log)

    def refuse(*args, **kwargs):
        raise AssertionError("no client or database may be opened once the budget is spent")

    monkeypatch.setattr(single.anthropic, "Anthropic", refuse)
    monkeypatch.setattr(single, "open_tools", refuse)
    with pytest.raises(spend.BudgetExceeded):
        single.run_brief("Which units first?", "TX", "hl")


class FakeClient:
    """Stands in for anthropic.Anthropic: one investigator message, then the writer's replies in turn.

    A reply is the writer's stop_reason and its text, which is a draft as JSON when all goes well."""

    def __init__(self, replies: list[tuple[str, str]]):
        self.replies = iter(replies)
        self.create_calls: list[dict] = []
        self.runner_calls: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(tool_runner=self.tool_runner))
        self.messages = SimpleNamespace(create=self.create)

    def tool_runner(self, **kwargs):
        self.runner_calls.append(kwargs)
        usage = SimpleNamespace(input_tokens=1000, output_tokens=200)
        return iter([SimpleNamespace(usage=usage, stop_reason="end_turn",
                                     content=[SimpleNamespace(type="text", text="Notes on unit 1.")])])

    def create(self, **kwargs):
        self.create_calls.append(kwargs)
        stop_reason, text = next(self.replies)
        usage = SimpleNamespace(input_tokens=2000, output_tokens=500)
        return SimpleNamespace(usage=usage, stop_reason=stop_reason,
                               content=[SimpleNamespace(type="text", text=text)])


class StubTools:
    """Stands in for DomainTools in `run_brief`: a ledger, and how many saved assessments a state and system hold."""

    def __init__(self, ledger: EvidenceLedger, assessments: int):
        self.ledger = ledger
        self.assessments = assessments
        self.counted: list[tuple[str, str]] = []

    def assessment_count(self, state: str, system: str) -> int:
        self.counted.append((state, system))
        return self.assessments


def drafted(brief: BriefDraft) -> tuple[str, str]:
    return "end_turn", brief.model_dump_json()


@pytest.mark.parametrize("reply", [("max_tokens", '{"question": "Which units first?", "ranking": [{"rank": 1'),
                                   ("refusal", "I can't help with that."),
                                   ("end_turn", '{"question": "Which units first?"}')])
def test_a_writer_reply_that_fails_is_still_logged(tmp_path, monkeypatch, reply):
    log = tmp_path / "llm-usage.jsonl"
    monkeypatch.setattr(spend, "USAGE_LOG", log)
    with pytest.raises(single.AgentFailed):
        single.write_brief("Which units first?", ledger_with_e1(), "notes", FakeClient([reply]))
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert [entry["purpose"] for entry in entries] == ["investigation"]  # the guard sees what the failed call cost
    assert entries[0]["cost"] == pytest.approx(2000 * 0.10 / 1e6 + 500 * 0.50 / 1e6)


def test_run_brief_retries_once_then_strips(tmp_path, monkeypatch):
    log = tmp_path / "llm-usage.jsonl"
    monkeypatch.setattr(spend, "USAGE_LOG", log)
    good = Reason(text="2.41 significant incidents per 1,000 mile-years", evidence=["E1"])
    first = draft([good, Reason(text="2.5 significant incidents", evidence=["E1"])])
    second = draft([good, Reason(text="3.7 significant incidents", evidence=["E1"])])
    client = FakeClient([drafted(first), drafted(second)])
    tools = StubTools(ledger_with_e1(), assessments=20)

    brief = single.run_brief("Which units first?", "TX", "hl", client=client, tools=tools)

    assert tools.counted == [("TX", "hl")]
    assert len(client.create_calls) == 2
    assert client.create_calls[0]["output_config"]["format"]["type"] == "json_schema"
    retry = json.dumps(client.create_calls[1]["messages"])
    assert "rank 1 reason 2" in retry and "2.5 significant incidents" in retry
    assert "rank 1 reason" not in json.dumps(client.create_calls[0]["messages"])
    assert [tool.name for tool in client.runner_calls[0]["tools"]] == [
        "rank_operators", "operator_profile", "enforcement_history", "cited_sections", "section_text",
        "operator_community", "similar_operators"]
    assert [reason.text for reason in brief.ranking[0].reasons] == [good.text]
    assert len(brief.removed_claims) == 1 and "3.7 significant incidents" in brief.removed_claims[0]
    assert brief.build_id == "test-build"
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(entries) == 3  # the investigator's message and the two drafts
    assert entries[0]["cost"] == pytest.approx(1000 * 0.10 / 1e6 + 200 * 0.50 / 1e6)


def test_no_brief_is_written_on_an_empty_ranking(tmp_path, monkeypatch):
    monkeypatch.setattr(spend, "USAGE_LOG", tmp_path / "llm-usage.jsonl")
    monkeypatch.setattr(single, "make_client", lambda: pytest.fail("no client may be made without a ranking"))
    client = FakeClient([])
    tools = StubTools(ledger_with_e1(), assessments=0)

    message = r"No saved ranking for TX hl: run phmsa-kg backtest, then phmsa-kg rank --state TX --system hl --save"
    with pytest.raises(single.AgentFailed, match=message):
        single.run_brief("Which units first?", "tx", "HL", client=None, tools=tools)
    with pytest.raises(single.AgentFailed):
        single.run_brief("Which units first?", "TX", "hl", client=client, tools=tools)

    assert tools.counted == [("TX", "hl")] * 2  # the count is asked in the project's spelling
    assert client.runner_calls == [] and client.create_calls == []
    assert not (tmp_path / "llm-usage.jsonl").exists()  # nothing was spent


@pytest.mark.llm
def test_brief_end_to_end():
    neo4j = pytest.importorskip("neo4j")
    from phmsa_kg import config
    from phmsa_kg.agents.tools import DomainTools

    client = single.make_client()
    if not client.auth_headers:
        pytest.skip("no Anthropic credentials (set ANTHROPIC_API_KEY in the environment or .env)")
    uri, user, password = config.neo4j_settings()
    try:
        driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))
        driver.verify_connectivity()
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        pytest.skip(f"Neo4j is not reachable: {exc}")
    with driver:  # this test reads the loaded database and never clears it
        with driver.session() as session:
            builds = session.run("MATCH (b:Build {project: 'phmsa-kg'}) RETURN count(b) AS n").single()["n"]
        if not builds:
            pytest.skip("Neo4j holds no build (run make build)")
        tools = DomainTools(driver, EvidenceLedger(single.build_id(driver)))
        if not tools.assessment_count("TX", "hl"):
            pytest.skip("Neo4j holds no saved ranking for TX hl (run phmsa-kg backtest, then rank --save)")
        before = spend.spent()
        brief = single.run_brief(single.default_question("TX", "hl"), "TX", "hl", client=client, tools=tools)
        cost = spend.spent() - before
    assert len(brief.ranking) >= 3
    assert check_citations(brief, tools.ledger) == []
    assert cost < 0.10


def _tool_use_then_end(uses):
    def tool_runner(**kwargs):
        usage = SimpleNamespace(input_tokens=1000, output_tokens=200)
        text = [SimpleNamespace(type="text", text="notes")]
        return iter([SimpleNamespace(usage=usage, stop_reason="tool_use", content=text)] * uses
                    + [SimpleNamespace(usage=usage, stop_reason="end_turn", content=text)])
    return tool_runner


def test_tool_turns_are_guarded_with_a_real_estimate_and_the_last_is_not(monkeypatch):
    seen = []
    monkeypatch.setattr(spend, "guard", lambda estimate, purpose: seen.append(estimate))
    client = FakeClient([])
    client.beta.messages.tool_runner = _tool_use_then_end(2)
    notes = single.investigate("q", "TX", "hl", StubTools(ledger_with_e1(), 1), client)
    assert notes == "notes" and len(seen) == 2  # two turns continue; none after the final message
    assert all(estimate > spend.estimate(1000, 16000, single.MODEL) * 0.99 for estimate in seen)


def test_a_finished_investigation_is_never_discarded_by_the_guard():
    spend.USAGE_LOG.write_text(json.dumps({"cost": 24.99999, "purpose": "earlier"}) + "\n")
    client = FakeClient([])
    client.beta.messages.tool_runner = _tool_use_then_end(0)
    # the only message is the final one: its cost is logged, then no guard runs, so the notes come back
    assert single.investigate("q", "TX", "hl", StubTools(ledger_with_e1(), 1), client) == "notes"


def test_an_unknown_model_ends_the_brief_with_one_line(monkeypatch, capsys):
    from contextlib import nullcontext

    from phmsa_kg import cli
    from phmsa_kg.llm import pricing

    def unknown(*args, **kwargs):
        raise pricing.UnknownModel("No prices for model 'claude-nope'")

    monkeypatch.setattr(single, "open_tools", lambda: nullcontext(SimpleNamespace(ledger=None)))
    monkeypatch.setattr(single, "run_brief", unknown)
    args = SimpleNamespace(state="TX", system="hl")
    assert cli.brief_command(args) == 1
    assert capsys.readouterr().err.strip() == "No prices for model 'claude-nope'"
