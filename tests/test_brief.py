import json
from types import SimpleNamespace

import pytest

from phmsa_kg.agents import single
from phmsa_kg.agents.brief import BriefDraft, RankedUnit, Reason, RuleToCheck, check_citations, strip_failing
from phmsa_kg.agents.ledger import EvidenceLedger

SOURCE = "https://hemanthrayuduu.github.io/phmsa-knowledge-graph/id/cfr/49/195.573"


def ledger_with_e1() -> EvidenceLedger:
    ledger = EvidenceLedger("test-build")
    ledger.record("operator_profile", {"operator_id": 1}, {"sig_rate": 2.4137, "incidents": 31}, [SOURCE])
    return ledger


def draft(reasons: list[Reason], rules: list[RuleToCheck] | None = None) -> BriefDraft:
    unit = RankedUnit(rank=1, operator="1", operator_name="A CO", reasons=reasons, rules_to_check=rules or [])
    return BriefDraft(question="Which units first?", ranking=[unit], caveats=[])


def test_check_citations():
    brief = draft(
        [Reason(text="2.41 significant incidents per 1,000 mile-years", evidence=["E1"]),
         Reason(text="2.5 significant incidents per 1,000 mile-years", evidence=["E1"]),
         Reason(text="31 incidents", evidence=["E9"]),
         Reason(text="31 incidents", evidence=[])],
        [RuleToCheck(section="195.452", why="alleged in past cases", evidence=["E1"]),
         RuleToCheck(section="195.573", why="alleged in past cases", evidence=["E1"])])
    failures = check_citations(brief, ledger_with_e1())
    assert len(failures) == 4
    assert "rank 1 reason 2" in failures[0] and "2.5" in failures[0]
    assert "rank 1 reason 3" in failures[1] and "E9" in failures[1]
    assert "rank 1 reason 4" in failures[2]
    assert "rank 1 rule 1" in failures[3] and "195.452" in failures[3]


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
    monkeypatch.setattr(single, "USAGE_LOG", log)

    def refuse(*args, **kwargs):
        raise AssertionError("no client or database may be opened once the budget is spent")

    monkeypatch.setattr(single.anthropic, "Anthropic", refuse)
    monkeypatch.setattr(single, "open_tools", refuse)
    with pytest.raises(single.BudgetExceeded):
        single.run_brief("Which units first?", "TX", "hl")


class FakeClient:
    """Stands in for anthropic.Anthropic: one investigator message, then the writer's drafts in turn."""

    def __init__(self, drafts: list[BriefDraft]):
        self.drafts = iter(drafts)
        self.parse_calls: list[dict] = []
        self.runner_calls: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(tool_runner=self.tool_runner))
        self.messages = SimpleNamespace(parse=self.parse)

    def tool_runner(self, **kwargs):
        self.runner_calls.append(kwargs)
        usage = SimpleNamespace(input_tokens=1000, output_tokens=200)
        return iter([SimpleNamespace(usage=usage, stop_reason="end_turn",
                                     content=[SimpleNamespace(type="text", text="Notes on unit 1.")])])

    def parse(self, **kwargs):
        self.parse_calls.append(kwargs)
        usage = SimpleNamespace(input_tokens=2000, output_tokens=500)
        return SimpleNamespace(usage=usage, stop_reason="end_turn", parsed_output=next(self.drafts))


def test_run_brief_retries_once_then_strips(tmp_path, monkeypatch):
    log = tmp_path / "llm-usage.jsonl"
    monkeypatch.setattr(single, "USAGE_LOG", log)
    good = Reason(text="2.41 significant incidents per 1,000 mile-years", evidence=["E1"])
    first = draft([good, Reason(text="2.5 significant incidents", evidence=["E1"])])
    second = draft([good, Reason(text="3.7 significant incidents", evidence=["E1"])])
    client = FakeClient([first, second])
    tools = SimpleNamespace(ledger=ledger_with_e1())

    brief = single.run_brief("Which units first?", "TX", "hl", client=client, tools=tools)

    assert len(client.parse_calls) == 2
    retry = json.dumps(client.parse_calls[1]["messages"])
    assert "rank 1 reason 2" in retry and "2.5 significant incidents" in retry
    assert "rank 1 reason" not in json.dumps(client.parse_calls[0]["messages"])
    assert [tool.name for tool in client.runner_calls[0]["tools"]] == [
        "rank_operators", "operator_profile", "enforcement_history", "cited_sections", "section_text"]
    assert [reason.text for reason in brief.ranking[0].reasons] == [good.text]
    assert len(brief.removed_claims) == 1 and "3.7 significant incidents" in brief.removed_claims[0]
    assert brief.build_id == "test-build"
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(entries) == 3  # the investigator's message and the two drafts
    assert entries[0]["cost"] == pytest.approx(1000 * 0.10 / 1e6 + 200 * 0.50 / 1e6)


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
        tools = DomainTools(driver, EvidenceLedger(single.build_id(driver)))
        before = single.logged_cost()
        brief = single.run_brief(single.default_question("TX", "hl"), "TX", "hl", client=client, tools=tools)
        cost = single.logged_cost() - before
    assert len(brief.ranking) >= 3
    assert check_citations(brief, tools.ledger) == []
    assert cost < 0.10
