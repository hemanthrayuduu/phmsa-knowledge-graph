"""The single agent, over the domain MCP server: one model investigates through the tools, a second call writes the
brief (CQ8) or the answer to any question, and code checks every claim against the evidence ledger before anyone sees
it. Then code saves the checked result as an investigation.

Every tool result is recorded in the ledger, with its evidence ID, before the model reads it (`mcp_client`). Every model
call goes through `phmsa_kg.llm`: the shared spend guard stops it before any call once the logged spend reaches the
stop, which keeps the project inside its $30 LLM budget, and each step is traced without its text. The investigator
runs at effort medium and the writer at high; Haiku 5.5's default is medium, so both are set.
"""

from __future__ import annotations

import json
import time
import warnings
from datetime import date
from pathlib import Path
from typing import Any

import anthropic
from pydantic import BaseModel, ValidationError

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
from phmsa_kg.analytics.graph import AS_OF_LATEST
from phmsa_kg.llm import calls, pricing, spend
from phmsa_kg.llm.calls import make_async_client
from phmsa_kg.llm.trace import Trace, new_run_id

MODEL = "claude-haiku-5-5"
MAX_TOKENS = 16000
# The writer's reply carries its thinking at effort high and, for a state with many scored units, a long
# brief: 16,000 cut off the largest. 21,000 is near the most the SDK sends without streaming (21,333).
WRITER_MAX_TOKENS = 21_000
MAX_ITERATIONS = 12  # replies the investigator's loop asks for at most
PURPOSE = "investigation"  # the spend ceiling the investigator and the writer count against
SETUP = "single"
INVESTIGATOR, ANSWERER, WRITER = "investigator-v2", "answerer-v1", "writer-v3"  # prompt versions: the files' names
PROMPTS = Path(__file__).parent / "prompts"
TOOL_EFFORT, WRITER_EFFORT = "medium", "high"
CACHE = {"type": "ephemeral"}
SYSTEM_NAMES = {"hl": "hazardous liquid", "gt": "gas transmission"}
BRIEF_TOOLS = ("rank_operators", "operator_profile", "enforcement_history", "cited_sections", "section_text",
               "operator_community", "similar_operators")

BudgetExceeded = spend.BudgetExceeded


class AgentFailed(RuntimeError):
    """A model refused, ran out of tokens, or returned nothing usable; or the graph can't answer."""


def prompt(version: str) -> str:
    return (PROMPTS / f"{version}.md").read_text()


def default_question(state: str, system: str) -> str:
    return (f"Which {SYSTEM_NAMES[system]} units in {state} should inspectors look at first, "
            "and which rules should they check?")


def _check_stop(stop_reason: str | None, what: str, trace: Trace) -> None:
    if stop_reason == "refusal":
        calls.log_refusal({"role": what, "model": MODEL}, PURPOSE, None, trace.run_id)
    if stop_reason in ("refusal", "max_tokens"):
        raise AgentFailed(f"The {what} stopped with stop_reason {stop_reason!r}, so its answer can't be trusted.")


ITERATION_CAP_NOTE = "no notes: the step reached its iteration cap"
TOOL_RESULT_TOKENS = 8000  # allowed for the results of the tools run between two turns


def first_turn_estimate(params: dict[str, Any]) -> float:
    """The worst case of a tool loop's first turn: its system prompt, its tools' definitions and its question, written
    to the cache, then a full `max_tokens` reply."""
    prompt = {"system": params["system"], "messages": params["messages"],
              "tools": [tool.to_dict() for tool in params["tools"]]}
    return spend.estimate(spend.prompt_estimate(prompt), params["max_tokens"], params["model"], cache=True)


def next_turn_estimate(message: Any) -> float:
    """The worst case of the turn after `message`: its whole prompt so far, its reply and the tool results, written to
    the cache, then a full `max_tokens` reply."""
    prompt_tokens = (pricing.prompt_tokens(message.usage) + (getattr(message.usage, "output_tokens", None) or 0)
                     + TOOL_RESULT_TOKENS)
    return spend.estimate(prompt_tokens, MAX_TOKENS, MODEL, cache=True)


async def _tool_loop(client: Any, version: str, tools: list[Any], content: str, trace: Trace,
                     max_iterations: int) -> str:
    """Run one tool loop to its end and return the model's last text. The runner's parameters pass the same refusal as
    every call, and the first turn is guarded with its worst case. Each turn is recorded and traced, and a turn that
    asks for another is guarded, so the next is not requested once the stop or the ceiling would be reached. The last
    message is never guarded, so a finished investigation is kept."""
    params: dict[str, Any] = {
        "model": MODEL, "max_tokens": MAX_TOKENS, "output_config": {"effort": TOOL_EFFORT}, "cache_control": CACHE,
        "system": [{"type": "text", "text": prompt(version)}], "tools": tools,
        "messages": [{"role": "user", "content": content}], "max_iterations": max_iterations}
    calls.refuse_forbidden(params)
    spend.guard(first_turn_estimate(params), PURPOSE)
    runner = client.beta.messages.tool_runner(**params)
    last = None
    started = time.monotonic()
    async for message in runner:  # one message for each turn of the loop
        calls.account(message, model=MODEL, effort=TOOL_EFFORT, purpose=PURPOSE, role=version.rsplit("-", 1)[0],
                      trace=trace, prompt_version=version, latency=time.monotonic() - started)
        last = message
        if message.stop_reason == "tool_use":
            spend.guard(next_turn_estimate(message), PURPOSE)
        started = time.monotonic()
    if last is None:
        raise AgentFailed("The investigation made no request.")
    _check_stop(last.stop_reason, "investigation", trace)
    text = calls.text_of(last)
    if last.stop_reason == "tool_use" and not text.strip():  # the iteration cap ended it while it still wanted tools
        return ITERATION_CAP_NOTE
    return text


async def investigate(question: str, state: str, system: str, tools: ToolBox, client: Any, ledger: EvidenceLedger,
                      trace: Trace, max_iterations: int = MAX_ITERATIONS) -> str:
    """Let the model call the brief's tools until it has its notes. Every result lands in `ledger`. Returns the
    notes."""
    runner_tools = tools.runner_tools(ledger, BRIEF_TOOLS, trace, role="investigator", prompt_version=INVESTIGATOR)
    content = f"{question}\n\nState: {state}. System: {system} ({SYSTEM_NAMES[system]})."
    return await _tool_loop(client, INVESTIGATOR, runner_tools, content, trace, max_iterations)


async def explore(question: str, as_of: date, tools: ToolBox, client: Any, ledger: EvidenceLedger, trace: Trace,
                  max_iterations: int = MAX_ITERATIONS) -> str:
    """Let the model answer any question with every tool a model may use: the domain tools, `cypher` and `sparql`.
    A tool that takes a date and is called without one reads `as_of`. Returns the notes."""
    runner_tools = tools.runner_tools(ledger, None, trace, role="answerer", prompt_version=ANSWERER, as_of=as_of)
    content = f"{question}\n\nAnswer as of {as_of.isoformat()}: facts dated after it don't count."
    return await _tool_loop(client, ANSWERER, runner_tools, content, trace, max_iterations)


async def _write(model_class: type[BaseModel], content: str, client: Any, trace: Trace,
                 failures: list[str] | None) -> Any:
    """The writer's structured draft. On a retry, `failures` are the claims that failed the citation check; the first
    message is the same, so the retry reads it from the cache."""
    blocks: list[dict[str, Any]] = [{"type": "text", "text": content, "cache_control": CACHE}]
    if failures:
        blocks.append({"type": "text", "text": "These claims failed the citation check. Fix each so that it states only "
                                               "what its cited evidence shows, or drop it:\n"
                                               + "\n".join(f"- {failure}" for failure in failures)})
    try:  # `calls.acreate` and not `messages.parse`: parse raises on a refused or cut-off reply before it is recorded
        response = await calls.acreate(
            client, purpose=PURPOSE, role="writer", trace=trace, prompt_version=WRITER, model=MODEL,
            max_tokens=WRITER_MAX_TOKENS, system=[{"type": "text", "text": prompt(WRITER), "cache_control": CACHE}],
            messages=[{"role": "user", "content": blocks}],
            output_config={"effort": WRITER_EFFORT,
                           "format": {"type": "json_schema", "schema": anthropic.transform_schema(model_class)}})
    except calls.LLMFailure as failure:
        raise AgentFailed(f"The writer stopped without a usable answer: {failure}") from failure
    try:
        return model_class.model_validate_json(calls.text_of(response))
    except ValidationError as invalid:
        raise AgentFailed(f"The writer's reply doesn't fit its schema: {invalid}") from invalid


def _ledger_json(ledger: EvidenceLedger) -> str:
    return json.dumps([item.model_dump() for item in ledger.items])


async def write_brief(question: str, ledger: EvidenceLedger, notes: str, client: Any,
                      failures: list[str] | None = None, trace: Trace | None = None) -> BriefDraft:
    """The writer's brief, at effort high."""
    content = (f"Write the brief.\n\nQuestion: {question}\n\nInvestigator's notes:\n{notes}\n\n"
               f"Evidence ledger (JSON):\n{_ledger_json(ledger)}")
    trace = trace or Trace(new_run_id(), PURPOSE, build_id=ledger.build_id)
    return await _write(BriefDraft, content, client, trace, failures)


async def write_answer(question: str, as_of: date, ledger: EvidenceLedger, notes: str, client: Any,
                       failures: list[str] | None = None, trace: Trace | None = None) -> AnswerDraft:
    """The writer's answer, at effort high."""
    content = (f"Write the answer.\n\nQuestion: {question}\n\nAs of: {as_of.isoformat()}\n\nInvestigator's notes:\n"
               f"{notes}\n\nEvidence ledger (JSON):\n{_ledger_json(ledger)}")
    trace = trace or Trace(new_run_id(), PURPOSE, build_id=ledger.build_id)
    return await _write(AnswerDraft, content, client, trace, failures)


def ranking_date(ledger: EvidenceLedger) -> str:
    """The date of the risk assessments the first ranking in the ledger came from."""
    for item in ledger.items:
        if item.tool == "rank_operators" and isinstance(item.values, dict) and item.values.get("as_of"):
            return str(item.values["as_of"])
    return "unknown"


async def _save(tools: ToolBox, result: Brief | Answer, ledger: EvidenceLedger, trace: Trace,
                versions: list[str], setup: str = SETUP) -> str | None:
    """Save the checked result, the one write. A failed save (a refusal, the database or its connection failing)
    keeps the result: it warns, and returns None."""
    run = {"run_id": trace.run_id, "setup": setup, "model": MODEL, "prompt_versions": versions}
    try:
        return await tools.save(result.model_dump(exclude={"investigation"}), ledger, run)
    except Exception as failure:  # noqa: BLE001  whatever stopped the save, the checked result is kept
        warnings.warn(f"The investigation wasn't saved: {type(failure).__name__}: {failure}", RuntimeWarning,
                      stacklevel=2)
        return None


async def ranked_build(tools: ToolBox, state: str, system: str) -> tuple[str, str, str]:
    """The state and system as the tools take them, and the build of the saved ranking for them, checked by code
    before any model is asked (no model reads it). Raises AgentFailed when there is no saved ranking."""
    state, system = state.upper(), system.lower()
    found = await tools.peek("rank_operators", {"state": state, "system": system, "k": 1})
    if found.is_error:
        message = " ".join(getattr(block, "text", "") for block in found.content)
        raise AgentFailed(f"The ranking for {state} {system} couldn't be read: {message}")
    item = found.structured_content or {}
    if not item.get("values", {}).get("found"):
        raise AgentFailed(f"No saved ranking for {state} {system}: run phmsa-kg backtest, then "
                          f"phmsa-kg rank --state {state} --system {system} --save")
    return state, system, str(item.get("build_id", UNKNOWN))


async def run_brief(question: str, state: str, system: str, client: Any = None, tools: ToolBox | None = None,
                    ledger: EvidenceLedger | None = None, run_id: str | None = None, save: bool = True) -> Brief:
    """Investigate, write the brief, check its citations, and when claims fail, write it once more with the failures.

    What still fails then is stripped into `removed_claims`, and the brief is saved as an investigation. Pass `ledger`
    to keep it afterwards, and `tools` to use an open connection; without them, the brief starts the domain server for
    the run. With no saved ranking for the state and system, it raises AgentFailed before it makes a client or any
    model call.
    """
    spend.guard(0.0, PURPOSE)
    if tools is None:
        async with open_tools() as opened:
            return await run_brief(question, state, system, client, opened, ledger, run_id, save)
    state, system, build_id = await ranked_build(tools, state, system)
    if client is None:
        client = make_async_client()
    ledger = ledger if ledger is not None else EvidenceLedger()
    if ledger.build_id == UNKNOWN:
        ledger.build_id = build_id
    trace = Trace(run_id or new_run_id(), PURPOSE, build_id=ledger.build_id)
    notes = await investigate(question, state, system, tools, client, ledger, trace)
    ledger.tell("write", None)
    draft = await write_brief(question, ledger, notes, client, trace=trace)
    failures = check_citations(draft, ledger)
    if failures:
        draft = await write_brief(question, ledger, notes, client, failures, trace=trace)
        failures = check_citations(draft, ledger)
    brief = strip_failing(draft, failures, as_of=ranking_date(ledger), build_id=ledger.build_id)
    if save:
        brief.investigation = await _save(tools, brief, ledger, trace, [INVESTIGATOR, WRITER])
    return brief


async def answer(question: str, as_of: date | None = None, client: Any = None, tools: ToolBox | None = None,
                 ledger: EvidenceLedger | None = None, run_id: str | None = None, save: bool = True) -> Answer:
    """Answer any question with every tool a model may use, write the answer with its structured result, check it,
    write it once more with the failures, strip what still fails, and save it as an investigation. `as_of` is the
    date the facts are read as of (the latest, 2026-08-31, when None)."""
    spend.guard(0.0, PURPOSE)
    if tools is None:
        async with open_tools() as opened:
            return await answer(question, as_of, client, opened, ledger, run_id, save)
    if client is None:
        client = make_async_client()
    day = as_of or AS_OF_LATEST
    ledger = ledger if ledger is not None else EvidenceLedger()
    trace = Trace(run_id or new_run_id(), PURPOSE, build_id=ledger.build_id)
    notes = await explore(question, day, tools, client, ledger, trace)
    ledger.tell("write", None)
    draft = await write_answer(question, day, ledger, notes, client, trace=trace)
    failures = check_answer(draft, ledger)
    if failures:
        draft = await write_answer(question, day, ledger, notes, client, failures, trace=trace)
        failures = check_answer(draft, ledger)
    result = strip_answer(draft, failures, as_of=day.isoformat(), build_id=ledger.build_id)
    if save:
        result.investigation = await _save(tools, result, ledger, trace, [ANSWERER, WRITER])
    return result
