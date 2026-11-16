"""The multi-agent investigation: a supervisor plans, the specialists run the plan in waves, a writer sees only the
question and the evidence ledger, and code checks and saves the result.

One event loop: the steps of a wave run under `asyncio.gather`-style concurrency, so evidence IDs follow the order
the results come back. A step receives the notes of the steps it depends on; the writer never sees any notes. Three
caps hold the whole investigation: `MAX_STEPS` in the plan, `MAX_TOOL_CALLS` across every specialist (the ledger counts
them), and the specialists' turns each. All model calls go through `phmsa_kg.llm`, so the spend guard stops them.
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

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

__all__ = ["MAX_STEPS", "AgentFailed", "BudgetExceeded", "run_investigation", "run_plan", "spent"]


def spent() -> float:
    """The logged spend so far, for the app."""
    return spend.spent()


async def _wave(steps: list[Step], notes: dict[str, str], tools: ToolBox, client: Any, ledger: EvidenceLedger,
                trace: Trace, as_of: date | None) -> None:
    """Run a wave's steps side by side. When one fails the others are cancelled, and its error is raised."""
    tasks = {asyncio.ensure_future(specialists.run_step(
        step, {need: notes[need] for need in step.depends_on}, tools, client, ledger, trace, as_of)): step
        for step in steps}
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    for task in done:
        if task.exception() is not None:
            raise task.exception()  # type: ignore[misc]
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
    plan = await supervisor.plan_for(question, client, trace, day)
    await run_plan(plan, tools, client, ledger, trace, day)
    versions = _versions(plan)
    if state and system:
        result: Brief | Answer = await _brief(question, ledger, client, trace)
    else:
        result = await _answer(question, day or AS_OF_LATEST, ledger, client, trace)
    if save:
        result.investigation = await single._save(tools, result, ledger, trace, versions, setup=SETUP)
    return result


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
