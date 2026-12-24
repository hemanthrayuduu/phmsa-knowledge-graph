"""Live questions on a copy strangers can reach: they are limited, counted at what they cost, and never saved. The
investigation is a stand-in: no test calls the API or a database."""

import json
import threading
from types import SimpleNamespace

import pytest

from phmsa_kg import config
from phmsa_kg.agents import allowance, orchestrator
from phmsa_kg.agents.allowance import PER_QUESTION, PER_VISITOR, CountUnavailable, LimitReached
from phmsa_kg.agents.brief import Answer
from phmsa_kg.llm import spend

MODEL = "claude-haiku-5-5"


def an_answer():
    return Answer(question="How many?", claims=[], result={"kind": "number", "value": 3.0, "items": []}, caveats=[],
                  as_of="2026-08-31", build_id="b-test")


def spends(tokens):
    spend.record(SimpleNamespace(input_tokens=tokens, output_tokens=0), model=MODEL, purpose="investigation", run_id="r")


@pytest.fixture
def copy(monkeypatch, tmp_path):
    """A public copy with a key and a count file. `ran` lists what the stand-in investigation was asked."""
    monkeypatch.setenv(orchestrator.PUBLIC, "1")
    monkeypatch.setenv("PHMSA_KG_ALLOWANCE", str(tmp_path / "count.json"))
    monkeypatch.setattr(config, "anthropic_key", lambda: "made-up")
    monkeypatch.setattr(spend, "USAGE_LOG", tmp_path / "usage.jsonl")
    ran = []

    async def investigate(question, setup, as_of, *, state, system, ledger, save):
        ran.append({"question": question, "save": save})
        spends(100_000)
        return an_answer()

    monkeypatch.setattr(orchestrator, "run_investigation", investigate)
    return SimpleNamespace(ran=ran, log=tmp_path / "usage.jsonl", count=tmp_path / "count.json")


def test_a_visitors_question_is_answered_counted_and_not_saved(copy):
    answer = orchestrator.ask("How many?", visitor="1.2.3.4")
    assert answer["result"]["result"]["value"] == 3.0 and answer["cost"] == pytest.approx(0.01)
    assert copy.ran == [{"question": "How many?", "save": False}]
    assert orchestrator.left("1.2.3.4").questions == PER_VISITOR - 1
    assert json.loads(copy.log.read_text())["purpose"] == "visitors"
    assert "1.2.3.4" not in copy.count.read_text() and "How many?" not in copy.count.read_text()


def test_the_limit_stops_a_visitor_before_anything_runs(copy):
    for _ in range(PER_VISITOR):
        orchestrator.ask("How many?", visitor="1.2.3.4")
    with pytest.raises(LimitReached):
        orchestrator.ask("How many?", visitor="1.2.3.4")
    assert len(copy.ran) == PER_VISITOR
    orchestrator.ask("How many?", visitor="5.6.7.8")  # someone else still can


def test_a_question_that_fails_costs_the_day_but_not_the_visitor(monkeypatch, copy):
    async def fails(*args, **kwargs):
        spends(100_000)
        raise orchestrator.AgentFailed("made up")

    monkeypatch.setattr(orchestrator, "run_investigation", fails)
    with pytest.raises(orchestrator.AgentFailed):
        orchestrator.ask("How many?", visitor="1.2.3.4")
    assert orchestrator.left("1.2.3.4").questions == PER_VISITOR
    assert 0.01 == pytest.approx(json.loads(copy.count.read_text())["spent"])


def test_a_question_the_visitor_gives_up_counts_as_asked(monkeypatch, copy):
    async def given_up(*args, **kwargs):
        spends(100_000)
        raise orchestrator.Stopped

    monkeypatch.setattr(orchestrator, "run_investigation", given_up)
    with pytest.raises(orchestrator.Stopped):
        orchestrator.ask("How many?", visitor="1.2.3.4")
    assert orchestrator.left("1.2.3.4").questions == PER_VISITOR - 1
    assert json.loads(copy.count.read_text())["held"] == {}


def test_a_question_that_was_begun_goes_on_without_the_page(monkeypatch, copy):
    monkeypatch.setattr(orchestrator, "graph_of", lambda result, ledger: {"nodes": [], "edges": []})
    job = orchestrator.follow(orchestrator.begin("How many?", title="A title", visitor="1.2.3.4"))
    assert job.title == "A title" and job.done.wait(10) and job.failure is None
    assert job.answer["question"] == "How many?" and job.answer["graph"] == {"nodes": [], "edges": []}
    assert orchestrator.left("1.2.3.4").questions == PER_VISITOR - 1


def test_one_question_can_never_cost_more_than_its_share(monkeypatch, copy):
    async def greedy(*args, **kwargs):
        while True:
            spend.guard(0.01, "investigation")
            spends(100_000)

    monkeypatch.setattr(orchestrator, "run_investigation", greedy)
    with pytest.raises(orchestrator.BudgetExceeded, match="This question"):
        orchestrator.ask("How many?", visitor="1.2.3.4")
    assert PER_QUESTION / 2 < spend.spent("visitors") <= PER_QUESTION + 1e-9


@pytest.mark.parametrize("missing", ["key", "count"])
def test_without_a_key_or_a_count_nothing_can_be_asked(monkeypatch, copy, missing):
    if missing == "key":
        monkeypatch.setattr(config, "anthropic_key", lambda: None)
    else:
        monkeypatch.delenv("PHMSA_KG_ALLOWANCE")
    assert orchestrator.left("1.2.3.4").questions == 0
    with pytest.raises(orchestrator.LiveQuestionsOff, match="off on this copy"):
        orchestrator.ask("How many?", visitor="1.2.3.4")
    assert not copy.ran


def test_a_count_that_cannot_be_read_turns_questions_off(monkeypatch, copy):
    def broken(*args):
        raise CountUnavailable("made up")

    monkeypatch.setattr(allowance.Allowance, "left", broken)
    monkeypatch.setattr(allowance.Allowance, "take", broken)
    assert orchestrator.left("1.2.3.4").questions == 0
    with pytest.raises(orchestrator.LiveQuestionsOff, match="right now"):
        orchestrator.ask("How many?", visitor="1.2.3.4")
    assert not copy.ran


def test_a_long_question_is_refused_and_does_not_count(copy):
    with pytest.raises(orchestrator.LiveQuestionsOff, match="characters"):
        orchestrator.ask("x" * (orchestrator.QUESTION_LENGTH + 1), visitor="1.2.3.4")
    assert not copy.ran and orchestrator.left("1.2.3.4").questions == PER_VISITOR


def test_only_a_few_questions_run_at_once(monkeypatch, copy):
    started, finish = threading.Semaphore(0), threading.Event()

    async def slow(*args, **kwargs):
        started.release()
        finish.wait(10)
        return an_answer()

    monkeypatch.setattr(orchestrator, "run_investigation", slow)
    threads = [threading.Thread(target=orchestrator.ask, args=("How many?",), kwargs={"visitor": str(n)})
               for n in range(orchestrator.AT_ONCE)]
    for thread in threads:
        thread.start()
    try:
        assert all(started.acquire(timeout=10) for _ in threads)
        with pytest.raises(orchestrator.LiveQuestionsOff, match="Other visitors"):
            orchestrator.ask("How many?", visitor="one more")
    finally:
        finish.set()
        for thread in threads:
            thread.join(10)
    orchestrator.ask("How many?", visitor="one more")  # the places are free again


def test_a_copy_that_is_not_public_has_no_limit_and_saves(monkeypatch, copy):
    monkeypatch.delenv(orchestrator.PUBLIC)
    orchestrator.ask("How many?", visitor="1.2.3.4")
    assert copy.ran[0]["save"] is True and not copy.count.exists()


@pytest.mark.parametrize(("value", "expected"), [("1", True), ("true", True), ("0", False), ("", False), (None, False)])
def test_public_is_read_from_the_environment(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv(orchestrator.PUBLIC, raising=False)
    else:
        monkeypatch.setenv(orchestrator.PUBLIC, value)
    assert orchestrator.public() is expected


def test_the_hosted_image_carries_every_folder_the_page_and_its_tools_read():
    copied = (config.ROOT / "deploy" / "Dockerfile").read_text()
    let_in = (config.ROOT / ".dockerignore").read_text().splitlines()
    for folder in ("src", "ontology", "queries", ".streamlit"):
        assert f"COPY {folder} ./{folder}\n" in copied and f"!{folder}" in let_in, folder
    assert "COPY deploy/build/rules ./data/build\n" in copied and "!deploy/build/rules" in let_in
    assert ".env" not in copied and "!.env" not in let_in and "!data" not in let_in
