"""The multi-agent investigation: a supervisor plans, the specialists run the plan in waves, a writer reports from the
question, the specialists' notes and the evidence ledger, and code checks and saves the result.

One event loop: the steps of a wave run under `asyncio.gather`-style concurrency, so evidence IDs follow the order
the results come back. A step receives the notes of the steps it depends on, and the writer receives every step's
notes, as the single agent's writer receives the investigator's. Every claim the writer makes is still checked against
the ledger, so a note can't carry an unsupported claim into the result. Three
caps hold the whole investigation: `MAX_STEPS` in the plan, `MAX_TOOL_CALLS` across every specialist (the ledger counts
them), and the specialists' turns each. All model calls go through `phmsa_kg.llm`, so the spend guard stops them.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from typing import Any

import anthropic

from phmsa_kg.agents import single, specialists, supervisor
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
from phmsa_kg.agents.mcp_client import ToolBox, open_tools
from phmsa_kg.agents.single import PURPOSE, WRITER, AgentFailed, BudgetExceeded
from phmsa_kg.agents.supervisor import MAX_STEPS, Plan, Step
from phmsa_kg.analytics.graph import AS_OF_LATEST
from phmsa_kg.llm import spend
from phmsa_kg.llm.calls import make_async_client
from phmsa_kg.llm.trace import Trace, new_run_id

SETUP = "multi"
SETUPS = ("single", "multi")

STOP_AT = spend.STOP_AT

__all__ = ["MAX_STEPS", "STOP_AT", "AgentFailed", "BudgetExceeded", "NoApiKey", "ask", "describe", "recall",
           "run_investigation", "run_plan", "spent"]


class NoApiKey(RuntimeError):
    """A live question needs an Anthropic API key, and there is none."""


def spent() -> float:
    """The logged spend so far, for the app."""
    return spend.spent()


def ask(question: str, setup: str = SETUP, as_of: date | None = None, state: str | None = None,
        system: str | None = None) -> dict[str, Any]:
    """A live question for the app, with a state and system for a brief. Returns the checked result and its ledger as
    plain data. Raises NoApiKey without a key (before any network call), BudgetExceeded at the spend stop."""
    ledger = EvidenceLedger()
    try:
        result = asyncio.run(run_investigation(question, setup, as_of, state=state, system=system, ledger=ledger))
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
            "ledger": [item.model_dump() for item in ledger.items]}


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


def describe(iri: str) -> dict[str, Any]:
    """A record's allow-listed properties, as the `describe_record` tool returns them (an evidence item)."""
    async def work() -> dict[str, Any]:
        async with open_tools() as tools:
            return _item_of(await tools.peek("describe_record", {"iri": iri}))

    return asyncio.run(work())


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
    notes = notes_text(plan, await run_plan(plan, tools, client, ledger, trace, day))
    versions = _versions(plan)
    if state and system:
        await _ensure_ranking(tools, state, system, ledger, trace)
        result: Brief | Answer = await _brief(question, ledger, client, trace, notes)
    else:
        result = await _answer(question, day or AS_OF_LATEST, ledger, client, trace, notes)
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


def notes_text(plan: Plan, notes: dict[str, str]) -> str:
    """Each step's notes, in plan order, headed by the step and its specialist."""
    return "\n".join(f"[{step.id}, {step.specialist}] {notes.get(step.id, '')}" for step in plan.steps)


async def _brief(question: str, ledger: EvidenceLedger, client: Any, trace: Trace, notes: str) -> Brief:
    """The writer sees the question, the specialists' notes and the ledger."""
    content = (f"Write the brief.\n\nQuestion: {question}\n\nSpecialists' notes:\n{notes}\n\n"
               f"Evidence ledger (JSON):\n{single._ledger_json(ledger)}")
    draft: BriefDraft = await single._write(BriefDraft, content, client, trace, None)
    failures = check_citations(draft, ledger)
    if failures:
        draft = await single._write(BriefDraft, content, client, trace, failures)
        failures = check_citations(draft, ledger)
    return strip_failing(draft, failures, as_of=single.ranking_date(ledger), build_id=ledger.build_id)


async def _answer(question: str, day: date, ledger: EvidenceLedger, client: Any, trace: Trace, notes: str) -> Answer:
    content = (f"Write the answer.\n\nQuestion: {question}\n\nAs of: {day.isoformat()}\n\nSpecialists' notes:\n"
               f"{notes}\n\nEvidence ledger (JSON):\n{single._ledger_json(ledger)}")
    draft: AnswerDraft = await single._write(AnswerDraft, content, client, trace, None)
    failures = check_answer(draft, ledger)
    if failures:
        draft = await single._write(AnswerDraft, content, client, trace, failures)
        failures = check_answer(draft, ledger)
    return strip_answer(draft, failures, as_of=day.isoformat(), build_id=ledger.build_id)
