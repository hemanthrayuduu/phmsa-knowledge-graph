"""The multi-agent investigation: a supervisor plans, the specialists run the plan in waves, a writer sees only the
question and the evidence ledger, and code checks and saves the result.

One event loop: the steps of a wave run under `asyncio.gather`-style concurrency, so evidence IDs follow the order
the results come back. A step receives the notes of the steps it depends on; the writer never sees any notes. Three
caps hold the whole investigation: `MAX_STEPS` in the plan, `MAX_TOOL_CALLS` across every specialist (the ledger counts
them), and the specialists' turns each. All model calls go through `phmsa_kg.llm`, so the spend guard stops them.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

import anthropic
import neo4j

from phmsa_kg import config
from phmsa_kg.agents import allowance, live, single, specialists, supervisor
from phmsa_kg.agents.allowance import CountUnavailable, Left, LimitReached
from phmsa_kg.agents.brief import (
    Answer,
    AnswerDraft,
    Brief,
    BriefDraft,
    check_answer,
    check_citations,
    strip_answer,
    strip_failing,
)
from phmsa_kg.agents.ledger import UNKNOWN, EvidenceLedger
from phmsa_kg.agents.live import Job, Stopped
from phmsa_kg.agents.mcp_client import ToolBox, open_tools
from phmsa_kg.agents.single import PURPOSE, WRITER, AgentFailed, BudgetExceeded
from phmsa_kg.agents.supervisor import MAX_STEPS, Plan, Step
from phmsa_kg.analytics.graph import AS_OF_LATEST
from phmsa_kg.llm import spend
from phmsa_kg.llm.calls import make_async_client
from phmsa_kg.llm.trace import Trace, new_run_id
from phmsa_kg.mcp_server.evidence_graph import EvidenceGraph
from phmsa_kg.mcp_server.graph_tools import GraphTools
from phmsa_kg.mcp_server.memory import Memory
from phmsa_kg.mcp_server.record_tools import RecordTools, kind_of

SETUP = "multi"
SETUPS = ("single", "multi")

STOP_AT = spend.STOP_AT

PUBLIC = "PHMSA_KG_PUBLIC"  # set to 1 where strangers can reach the app: it saves nothing, and its questions are limited
QUESTION_LENGTH = 300  # characters: the longest question a visitor of a public copy may ask
AT_ONCE = 2  # questions a public copy works on at the same time

__all__ = ["MAX_STEPS", "QUESTION_LENGTH", "STOP_AT", "AgentFailed", "BudgetExceeded", "Job", "LimitReached",
           "LiveQuestionsOff", "NoApiKey", "Stopped", "ask", "begin", "describe", "follow", "graph_of", "left", "listed",
           "openable", "opened", "overview", "public", "question_for", "recall", "run_investigation", "run_plan", "spent",
           "stop"]


class NoApiKey(RuntimeError):
    """A live question needs an Anthropic API key, and there is none."""


class LiveQuestionsOff(RuntimeError):
    """This copy can't take a live question now, and the reason, in words for the visitor."""


_places = threading.BoundedSemaphore(AT_ONCE)
_jobs = live.Jobs()


def public() -> bool:
    """Whether strangers can reach this copy, so that what they ask has to be limited."""
    return os.environ.get(PUBLIC, "").strip().lower() in ("1", "true", "yes")


def left(visitor: str) -> Left:
    """What a visitor of a public copy may still ask today. Without a key, or a place to keep the count, it is
    nothing."""
    counted = allowance.configured()
    if counted is None or not config.anthropic_key():
        return Left(0, "Live questions are off on this copy. The ready-made answers are open.")
    try:
        return counted.left(visitor)
    except CountUnavailable as failure:
        print(f"The count of visitors' questions can't be read: {failure}", file=sys.stderr)
        return Left(0, "Live questions can't be taken right now. The ready-made answers are open.")


def spent() -> float:
    """The logged spend so far, for the app."""
    return spend.spent()


def ask(question: str, setup: str = SETUP, as_of: date | None = None, state: str | None = None,
        system: str | None = None, *, visitor: str = "", tell: Callable[[str, Any], None] | None = None) -> dict[str, Any]:
    """A live question for the app, with a state and system for a brief. Returns the checked result, its ledger, what
    it cost in dollars and the seconds it took, as plain data. `tell` hears how it goes (`EvidenceLedger`).

    Raises NoApiKey without a key (before any network call) and BudgetExceeded at the spend stop. In a public copy the
    question counts for `visitor`, nothing is saved, and LimitReached or LiveQuestionsOff says why it can't start."""
    if not public():
        with spend.tab() as tab:
            return _asked(question, setup, as_of, state, system, tell, tab, save=True)
    counted = allowance.configured()
    if counted is None or not config.anthropic_key():
        raise LiveQuestionsOff(left(visitor).reason)
    if len(question) > QUESTION_LENGTH:
        raise LiveQuestionsOff(f"Keep the question under {QUESTION_LENGTH} characters.")
    if not _places.acquire(blocking=False):
        raise LiveQuestionsOff("Other visitors' questions are being answered right now. Try again in a minute.")
    try:
        try:
            hold = counted.take(visitor)
        except CountUnavailable as failure:
            print(f"The count of visitors' questions can't be kept: {failure}", file=sys.stderr)
            raise LiveQuestionsOff("Live questions can't be taken right now. The ready-made answers are open."
                                   ) from failure
        counts = False  # as one of the visitor's questions: not when it failed, but yes when they gave it up
        with spend.purpose_as("visitors"), spend.tab(allowance.PER_QUESTION) as tab:
            try:
                answer = _asked(question, setup, as_of, state, system, tell, tab, save=False)
                counts = True
                return answer
            except Stopped:
                counts = True
                raise
            finally:
                try:
                    counted.settle(hold, visitor, tab.spent, counts)
                except CountUnavailable as failure:  # the hold stays, so the day counts the question at its worst
                    print(f"A question's cost couldn't be counted: {failure}", file=sys.stderr)
    finally:
        _places.release()


def _asked(question: str, setup: str, as_of: date | None, state: str | None, system: str | None,
           tell: Callable[[str, Any], None] | None, tab: spend.Tab, save: bool) -> dict[str, Any]:
    ledger = EvidenceLedger(tell=tell)
    started = time.monotonic()
    try:
        result = asyncio.run(run_investigation(question, setup, as_of, state=state, system=system, ledger=ledger,
                                               save=save))
    except anthropic.AuthenticationError:
        raise NoApiKey("The Anthropic API rejected the key it was given (a 401). Check ANTHROPIC_API_KEY or the "
                       "profile or token in use.") from None
    except TypeError as failure:
        if "authentication" not in str(failure).lower():
            raise
        raise NoApiKey("There is no Anthropic API key, so a live question can't be asked. Set ANTHROPIC_API_KEY in "
                       "the environment or in .env; an `ant auth login` profile or ANTHROPIC_AUTH_TOKEN also work."
                       ) from None
    return {"kind": "brief" if isinstance(result, Brief) else "answer", "result": result.model_dump(),
            "ledger": [item.model_dump() for item in ledger.items], "cost": tab.spent,
            "seconds": time.monotonic() - started}


def begin(question: str, setup: str = SETUP, as_of: date | None = None, state: str | None = None,
          system: str | None = None, *, title: str = "", visitor: str = "") -> str:
    """Start a live question apart from the page that asks it, and return its ID for `follow`. The job's answer is
    what `ask` returns, with the question and its graph; its failure is what `ask` raises."""
    def work(tell: live.Tell) -> dict[str, Any]:
        answer = ask(question, setup, as_of, state, system, visitor=visitor, tell=tell)
        return {**answer, "question": question, "graph": graph_of(answer["result"], answer["ledger"])}

    return _jobs.begin(title or question, work)


def follow(name: str) -> Job | None:
    """A question that was begun, or None when this copy no longer holds it."""
    return _jobs.follow(name)


def stop(name: str) -> None:
    """Give a question up. It ends at its next step, and counts as asked."""
    _jobs.stop(name)


def question_for(state: str, system: str) -> str:
    """The question a brief for a state and system answers."""
    return single.default_question(state, system)


def recall(operator_id: int, k: int = 5) -> list[dict[str, Any]]:
    """The latest saved investigations about an operator, those of MCP clients too, each with its ledger. A read of
    the database only: no key, no model."""
    async def work() -> list[dict[str, Any]]:
        async with open_tools() as tools:
            found = await tools.peek("recall_investigations", {"operator_id": operator_id, "k": k,
                                                               "include_client_saved": True})
            item = _item_of(found)
            rows = list(item["values"]["investigations"])
            for row in rows:
                row["ledger"] = (await asyncio.to_thread(tools.memory.ledger_of, row["iri"])
                                 if tools.memory is not None else [])
            return rows

    return asyncio.run(work())


@contextmanager
def _graph() -> Iterator[GraphTools]:
    uri, user, password = config.neo4j_settings()
    with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
        yield GraphTools(driver)


BRIEF_FOR = re.compile(r"Which (hazardous liquid|gas transmission) units in ([A-Z]{2}) should inspectors look at first, "
                       r"and which rules should they check\?")  # `single.default_question`
OVERVIEW = """
CALL () { MATCH (i:Incident) RETURN count(i) AS incidents }
CALL () { MATCH (c:EnforcementCase) RETURN count(c) AS cases }
CALL () { MATCH (s:Section) RETURN count(s) AS rules }
CALL () { MATCH (o:Operator) RETURN count(o) AS operators }
RETURN incidents, cases, rules, operators
"""
RANKED = "MATCH (r:RiskAssessment) RETURN DISTINCT r.system AS system, r.state AS state ORDER BY system, state"


def overview() -> dict[str, Any]:
    """What the graph holds, for the app's first page: how many incidents, cases, rules and operators, and the states
    that have a ranking, for each system. A read of the database only."""
    with _graph() as graph:
        (counts, ranked), _ = graph._read(lambda tx: (tx.run(OVERVIEW).data(), tx.run(RANKED).data()))
    states: dict[str, list[str]] = {}
    for row in ranked:
        states.setdefault(row["system"], []).append(row["state"])
    return {**counts[0], "states": states}


def listed() -> list[dict[str, Any]]:
    """The investigations the agents saved, the newest of each question, the multi-agent one first. A brief for a
    state and system carries them as `state` and `system`. A read of the database only."""
    with _graph() as graph:
        rows = Memory(graph).listed()
    names = {name: system for system, name in single.SYSTEM_NAMES.items()}
    chosen: dict[str, dict[str, Any]] = {}
    for row in sorted(rows, key=lambda row: row["setup"] != SETUP):  # stable: the newest first within a setup
        kept = chosen.setdefault(row["question"], dict(row))
        found = BRIEF_FOR.fullmatch(row["question"])
        if found:
            kept |= {"system": names[found[1]], "state": found[2]}
    return sorted(chosen.values(), key=lambda row: row["created_at"], reverse=True)


def graph_of(result: dict[str, Any], ledger: list[dict[str, Any]]) -> dict[str, Any]:
    """The records behind a result and the links between them (`EvidenceGraph.of`). A read of the database only."""
    with _graph() as graph:
        return EvidenceGraph(graph).of(result, ledger)


def opened(iri: str) -> dict[str, Any] | None:
    """One saved investigation with its ledger, or None. A read of the database only."""
    with _graph() as graph:
        return Memory(graph).opened(iri)


def openable(iri: str) -> bool:
    """Whether `describe` knows this kind of record. A score, a cause or a community has no record to open."""
    return kind_of(iri) is not None


def describe(iri: str) -> dict[str, Any]:
    """A record's allow-listed properties, an evidence item: what the `describe_record` tool returns, read without
    starting the tool server, which takes seconds."""
    with _graph() as graph:
        return RecordTools(graph).describe_record(iri).model_dump()


def _item_of(result: Any) -> dict[str, Any]:
    if result.is_error:
        raise AgentFailed(" ".join(getattr(block, "text", "") for block in result.content) or "The tool failed.")
    return dict(result.structured_content or json.loads(result.content[0].text))


async def _wave(steps: list[Step], notes: dict[str, str], tools: ToolBox, client: Any, ledger: EvidenceLedger,
                trace: Trace, as_of: date | None) -> None:
    """Run a wave's steps side by side. When one fails the others are cancelled, and its error is raised."""
    # Parallel specialists each pass the spend guard against the same logged total, so a wave can overshoot the stop
    # by at most one turn per step: a few cents, inside the gap between the $25 stop and the $30 cap.
    tasks = {asyncio.ensure_future(specialists.run_step(
        step, {need: notes[need] for need in step.depends_on}, tools, client, ledger, trace, as_of)): step
        for step in steps}
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
    except BaseException:  # cancelled from outside (Ctrl-C, a timeout): no specialist keeps running or spending
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    errors = [(step, task.exception()) for task, step in tasks.items()
              if task in done and not task.cancelled() and task.exception() is not None]
    if errors:
        for _, error in errors:
            if isinstance(error, BudgetExceeded):
                raise error
        raise errors[0][1]  # type: ignore[misc]  # the first by step order
    for task, step in tasks.items():
        notes[step.id] = task.result()


async def run_plan(plan: Plan, tools: ToolBox, client: Any, ledger: EvidenceLedger, trace: Trace,
                   as_of: date | None = None) -> dict[str, str]:
    """Run the plan's steps in waves, and return each step's notes. A step waits for the steps it depends on and
    receives their notes; the steps of one wave run together."""
    notes: dict[str, str] = {}
    for wave in supervisor.waves(plan):
        await _wave(wave, notes, tools, client, ledger, trace, as_of)
    return notes


def _versions(plan: Plan) -> list[str]:
    used = sorted({specialists.PROMPT_OF[step.specialist] for step in plan.steps})
    return [supervisor.VERSION, *used, WRITER]


async def run_investigation(question: str, setup: str = SETUP, as_of: date | None = None, client: Any = None, *,
                            state: str | None = None, system: str | None = None, tools: ToolBox | None = None,
                            ledger: EvidenceLedger | None = None, run_id: str | None = None,
                            save: bool = True) -> Brief | Answer:
    """Investigate `question` with `setup` ("multi" by default, or "single") and return the checked result.

    With `state` and `system` the result is a brief for them, and with neither an answer to the question as of
    `as_of` (the latest date when None). Either way the citations are checked, the writer is asked once more with
    what failed, what still fails is stripped, and the result is saved as an investigation. Pass `ledger` to keep
    the evidence, and `tools` to use an open connection."""
    if setup not in SETUPS:
        raise ValueError(f"setup must be one of {', '.join(SETUPS)}, not {setup!r}")
    if setup == "single":
        if state and system:
            return await single.run_brief(question, state, system, client, tools, ledger, run_id, save)
        return await single.answer(question, as_of, client, tools, ledger, run_id, save)
    spend.guard(0.0, PURPOSE)
    if tools is None:
        async with open_tools() as opened:
            return await run_investigation(question, setup, as_of, client, state=state, system=system,
                                           tools=opened, ledger=ledger, run_id=run_id, save=save)
    build_id = UNKNOWN
    if state and system:
        state, system, build_id = await single.ranked_build(tools, state, system)
    if client is None:
        client = make_async_client()
    ledger = ledger if ledger is not None else EvidenceLedger()
    if ledger.build_id == UNKNOWN:
        ledger.build_id = build_id
    trace = Trace(run_id or new_run_id(), PURPOSE, build_id=ledger.build_id)
    day = as_of if as_of is not None or (state and system) else AS_OF_LATEST
    plan = await supervisor.plan_for(question, client, trace, day, state=state, system=system)
    ledger.tell("plan", plan)
    await run_plan(plan, tools, client, ledger, trace, day)
    versions = _versions(plan)
    if state and system:
        await _ensure_ranking(tools, state, system, ledger, trace)
    ledger.tell("write", None)
    if state and system:
        result: Brief | Answer = await _brief(question, ledger, client, trace)
    else:
        result = await _answer(question, day or AS_OF_LATEST, ledger, client, trace)
    if save:
        result.investigation = await single._save(tools, result, ledger, trace, versions, setup=SETUP)
    return result


RANK_K = 5  # the brief's five units


async def _ensure_ranking(tools: ToolBox, state: str, system: str, ledger: EvidenceLedger, trace: Trace) -> None:
    """A brief needs a recorded `rank_operators` result for its state and system. When the plan left it out, code makes
    the call through the recording session, so it is in the ledger and counted like any tool call."""
    def ranked(item: Any) -> bool:
        return item.tool == "rank_operators" and not (isinstance(item.values, dict) and item.values.get("error"))

    for item in ledger.items:
        if (ranked(item) and str(item.arguments.get("state", "")).upper() == state.upper()
                and str(item.arguments.get("system", "")).lower() == system.lower()):
            return
    await tools.call_recorded("rank_operators", {"state": state, "system": system, "k": RANK_K}, ledger, trace,
                              role="orchestrator")
    if not any(ranked(item) for item in ledger.items):
        raise AgentFailed(f"The ranking for {state} {system} could not be recorded, so no brief can be checked.")


NO_NOTES = "There are no notes: the evidence ledger below is everything there is."


async def _brief(question: str, ledger: EvidenceLedger, client: Any, trace: Trace) -> Brief:
    """The writer sees the question and the ledger only."""
    content = f"Write the brief.\n\nQuestion: {question}\n\n{NO_NOTES}\n\nEvidence ledger (JSON):\n" \
              f"{single._ledger_json(ledger)}"
    draft: BriefDraft = await single._write(BriefDraft, content, client, trace, None)
    failures = check_citations(draft, ledger)
    if failures:
        draft = await single._write(BriefDraft, content, client, trace, failures)
        failures = check_citations(draft, ledger)
    return strip_failing(draft, failures, as_of=single.ranking_date(ledger), build_id=ledger.build_id)


async def _answer(question: str, day: date, ledger: EvidenceLedger, client: Any, trace: Trace) -> Answer:
    content = (f"Write the answer.\n\nQuestion: {question}\n\nAs of: {day.isoformat()}\n\n{NO_NOTES}\n\n"
               f"Evidence ledger (JSON):\n{single._ledger_json(ledger)}")
    draft: AnswerDraft = await single._write(AnswerDraft, content, client, trace, None)
    failures = check_answer(draft, ledger)
    if failures:
        draft = await single._write(AnswerDraft, content, client, trace, failures)
        failures = check_answer(draft, ledger)
    return strip_answer(draft, failures, as_of=day.isoformat(), build_id=ledger.build_id)
