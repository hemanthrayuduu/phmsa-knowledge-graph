"""The single agent: one model investigates through the read-only tools, a second call writes the brief, and code
checks every claim against the evidence ledger before anyone sees it.

Every call goes through `phmsa_kg.llm`: the shared spend guard stops it before any call once the logged spend
reaches the stop, which keeps the project inside its $30 LLM budget, and each step is traced without its text.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import anthropic
import neo4j
from anthropic import beta_tool
from pydantic import ValidationError

from phmsa_kg import config
from phmsa_kg.agents.brief import Brief, BriefDraft, check_citations, strip_failing
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.llm import calls, pricing, spend
from phmsa_kg.llm.calls import make_client
from phmsa_kg.llm.trace import Trace, new_run_id
from phmsa_kg.mcp_server.evidence import Evidence
from phmsa_kg.mcp_server.graph_tools import GraphTools

MODEL = "claude-haiku-5-5"
MAX_TOKENS = 16000
PURPOSE = "investigation"  # the spend ceiling both the investigator and the writer count against
PROMPT_VERSION = "single-v1"
SYSTEM_NAMES = {"hl": "hazardous liquid", "gt": "gas transmission"}
BUILD = "MATCH (b:Build {project: 'phmsa-kg'}) RETURN b.id AS id"

INVESTIGATOR_PROMPT = """You investigate pipeline-safety risk for an inspector. Your tools read a knowledge graph of \
PHMSA incident, enforcement, mileage and federal rule data, and they are your only source.

Work in this order:
1. Call rank_operators first, with k=5, for the state and system you are asked about.
2. For each of the 5 units it returns, call operator_profile and enforcement_history.
3. Call section_text for the rules worth checking: the sections an operator's enforcement history cites most, and \
the sections cited for the causes behind its incidents (cited_sections lists them for a cause category).
4. Where it helps, call operator_community to see the community of companies with similar failure causes that an \
operator belongs to. Call similar_operators to see the companies most like an operator.

Use only what the tools returned. Every number, name and rule in your notes must come from a tool result, and you \
name the tool it came from. Add nothing from memory.
A rule cited in an enforcement case is an alleged violation, never a finding. Say "alleged".
An empty tool result means no data was found. It is never evidence that something did not happen.

Finish with short notes: for each of the top units, what the tools showed and which rules are worth checking."""

WRITER_PROMPT = """You write an inspection brief for a pipeline-safety inspector from an investigator's notes and an \
evidence ledger. The ledger holds every tool result, each with an evidence ID (E1, E2, ...).

- Every reason and every rule to check cites evidence IDs from the ledger, and states only what those items show.
- Copy numbers exactly as they appear in the evidence. Do not recompute, convert or add figures of your own. Rates in \
the evidence are per 1,000 mile-years.
- A rule cited in an enforcement case is an alleged violation, never a finding. Say "alleged" for cited rules, and \
write a rule's section as its number, like 195.452.
- Put mileage and data gaps under caveats.
- An empty or missing tool result means no data was found. It is never evidence that something did not happen.
- Write one ranked unit for each of the 5 units in the ledger's ranking, in rank order, and no others. `operator` is \
the operator id and `operator_name` its name. Give each unit its reasons and the rules to check, or none when the \
ledger supports none.

When you are told that claims failed the citation check, fix each one so that it states only what its cited \
evidence shows, or drop it."""


BudgetExceeded = spend.BudgetExceeded


class AgentFailed(RuntimeError):
    """A model refused, ran out of tokens, or returned nothing usable."""


def build_id(driver: neo4j.Driver) -> str:
    """The id of the build the database holds."""
    with driver.session() as session:
        rows = session.run(BUILD).data()
    if not rows:
        raise AgentFailed("The database holds no build: run make build first.")
    return str(rows[0]["id"])


class DomainTools:
    """The graph tools with a ledger, for the single agent until Task 8 moves it onto the MCP server: each call is
    recorded with an evidence ID, and the ledger item returns as a dict, so nothing reaches the model that the ledger
    doesn't hold."""

    def __init__(self, driver, ledger: EvidenceLedger):
        self.graph = GraphTools(driver)
        self.ledger = ledger

    def _record(self, item: Evidence) -> dict:
        return self.ledger.record(item.tool, item.arguments, item.values, item.sources).model_dump()

    def assessment_count(self, state: str, system: str) -> int:
        return self.graph.assessment_count(state, system)

    def rank_operators(self, state: str, system: str, k: int = 10) -> dict:
        return self._record(self.graph.rank_operators(state, system, k))

    def operator_profile(self, operator_id: int, state: str, system: str) -> dict:
        return self._record(self.graph.operator_profile(operator_id, state, system))

    def enforcement_history(self, operator_id: int, since_year: int = 2016) -> dict:
        return self._record(self.graph.enforcement_history(operator_id, since_year))

    def cited_sections(self, cause_category: str, system: str) -> dict:
        return self._record(self.graph.cited_sections(cause_category, system))

    def section_text(self, section: str) -> dict:
        return self._record(self.graph.section_text(section))

    def operator_community(self, operator_id: int, system: str) -> dict:
        return self._record(self.graph.operator_community(operator_id, system))

    def similar_operators(self, operator_id: int, k: int = 5) -> dict:
        return self._record(self.graph.similar_operators(operator_id, k))


@contextmanager
def open_tools() -> Iterator[DomainTools]:
    """The domain tools over the project's Neo4j, with a new ledger for the build it holds."""
    uri, user, password = config.neo4j_settings()
    with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
        yield DomainTools(driver, EvidenceLedger(build_id(driver)))


def default_question(state: str, system: str) -> str:
    return (f"Which {SYSTEM_NAMES[system]} units in {state} should inspectors look at first, "
            "and which rules should they check?")


def _check_stop(stop_reason: str | None, what: str) -> None:
    if stop_reason in ("refusal", "max_tokens"):
        raise AgentFailed(f"The {what} stopped with stop_reason {stop_reason!r}, so its answer can't be trusted.")


TOOL_RESULT_TOKENS = 8000  # allowed for the results of the tools run between two turns


def next_turn_estimate(message: Any) -> float:
    """The worst case of the turn after `message`: its whole prompt so far, its reply and the tool results, then a
    full `max_tokens` reply."""
    prompt = (pricing.prompt_tokens(message.usage) + (getattr(message.usage, "output_tokens", None) or 0)
              + TOOL_RESULT_TOKENS)
    return spend.estimate(prompt, MAX_TOKENS, MODEL)


def investigate(question: str, state: str, system: str, tools: DomainTools, client: anthropic.Anthropic,
                max_iterations: int = 12, trace: Trace | None = None) -> str:
    """Let the model call the tools until it has its notes. Every result lands in `tools.ledger`. Returns the notes."""

    @beta_tool
    def rank_operators(state: str, system: str, k: int = 10) -> str:
        """The top k units (operators) in a state and system by the latest saved risk assessments.

        Args:
            state: Two-letter state code, like TX.
            system: hl (hazardous liquid) or gt (gas transmission).
            k: How many units to return, from 1 to 50.
        """
        return json.dumps(tools.rank_operators(state, system, k))

    @beta_tool
    def operator_profile(operator_id: int, state: str, system: str) -> str:
        """An operator's incidents in a state and system since 2010: counts, the top 5 cause categories, the 5
        latest significant incidents and the latest year's onshore miles.

        Args:
            operator_id: The operator id from rank_operators.
            state: Two-letter state code, like TX.
            system: hl (hazardous liquid) or gt (gas transmission).
        """
        return json.dumps(tools.operator_profile(operator_id, state, system))

    @beta_tool
    def enforcement_history(operator_id: int, since_year: int = 2016) -> str:
        """An operator's enforcement cases opened since a year: counts by type, penalty totals and the 5
        most-cited rule sections. Every citation is alleged, not proven.

        Args:
            operator_id: The operator id from rank_operators.
            since_year: The first year to count cases from.
        """
        return json.dumps(tools.enforcement_history(operator_id, since_year))

    @beta_tool
    def cited_sections(cause_category: str, system: str) -> str:
        """The rule sections cited most often, as alleged violations, in enforcement cases that name incidents of
        a cause category (or its sub-causes) in a system.

        Args:
            cause_category: A top-level cause category, like CORROSION FAILURE.
            system: hl (hazardous liquid) or gt (gas transmission).
        """
        return json.dumps(tools.cited_sections(cause_category, system))

    @beta_tool
    def section_text(section: str) -> str:
        """A rule section's number, title, subpart title and the first 2,000 characters of its text.

        Args:
            section: The section number, like 195.452.
        """
        return json.dumps(tools.section_text(section))

    @beta_tool
    def operator_community(operator_id: int, system: str) -> str:
        """The saved community of companies with similar failure causes that an operator is in: its number and
        size, its top causes with their shares, and up to 10 of its members' names.

        Args:
            operator_id: The operator id from rank_operators.
            system: hl (hazardous liquid) or gt (gas transmission).
        """
        return json.dumps(tools.operator_community(operator_id, system))

    @beta_tool
    def similar_operators(operator_id: int, k: int = 5) -> str:
        """The k companies most like an operator by the causes of their incidents and the violation categories of
        their enforcement cases, most similar first, each with its similarity (cosine, from -1 to 1).

        Args:
            operator_id: The operator id from rank_operators.
            k: How many companies to return, from 1 to 5: only the 5 most similar are saved for each company.
        """
        return json.dumps(tools.similar_operators(operator_id, k))

    runner = client.beta.messages.tool_runner(
        model=MODEL, max_tokens=MAX_TOKENS, output_config={"effort": "medium"}, system=INVESTIGATOR_PROMPT,
        tools=[rank_operators, operator_profile, enforcement_history, cited_sections, section_text,
               operator_community, similar_operators],
        messages=[{"role": "user", "content": f"{question}\n\nState: {state}. System: {system} "
                                              f"({SYSTEM_NAMES[system]})."}],
        max_iterations=max_iterations)
    trace = trace or Trace(new_run_id(), PURPOSE, build_id=tools.ledger.build_id)
    last = None
    started = time.monotonic()
    for message in runner:  # one message for each turn of the loop
        calls.account(message, model=MODEL, effort="medium", purpose=PURPOSE, role="investigator", trace=trace,
                      prompt_version=PROMPT_VERSION, latency=time.monotonic() - started)
        last = message
        if message.stop_reason == "tool_use":  # another turn follows: it is not requested once the stop or the
            # ceiling would be reached. The last message is never guarded, so a finished investigation is kept.
            spend.guard(next_turn_estimate(message), PURPOSE)
        started = time.monotonic()
    if last is None:
        raise AgentFailed("The investigation made no request.")
    _check_stop(last.stop_reason, "investigation")
    return "".join(block.text for block in last.content if block.type == "text")


def write_brief(question: str, ledger: EvidenceLedger, notes: str, client: anthropic.Anthropic,
                failures: list[str] | None = None, trace: Trace | None = None) -> BriefDraft:
    """The writer's structured draft. On a retry, `failures` are the claims that failed the citation check."""
    content = (f"Question: {question}\n\nInvestigator's notes:\n{notes}\n\nEvidence ledger (JSON):\n"
               + json.dumps([item.model_dump() for item in ledger.items]))
    if failures:
        content += ("\n\nThese claims failed the citation check. Fix each so that it states only what its cited "
                    "evidence shows, or drop it:\n" + "\n".join(f"- {failure}" for failure in failures))
    trace = trace or Trace(new_run_id(), PURPOSE, build_id=ledger.build_id)
    try:  # `calls.create` and not `messages.parse`: parse raises on a refused or cut-off reply before it is recorded
        response = calls.create(
            client, purpose=PURPOSE, role="writer", trace=trace, prompt_version=PROMPT_VERSION, model=MODEL,
            max_tokens=16000, system=WRITER_PROMPT, messages=[{"role": "user", "content": content}],
            output_config={"format": {"type": "json_schema", "schema": anthropic.transform_schema(BriefDraft)}})
    except calls.LLMFailure as failure:
        raise AgentFailed(f"The brief stopped without a usable answer: {failure}") from failure
    text = "".join(block.text for block in response.content if block.type == "text")
    try:
        return BriefDraft.model_validate_json(text)
    except ValidationError as invalid:
        raise AgentFailed(f"The brief doesn't fit its schema: {invalid}") from invalid


def ranking_date(ledger: EvidenceLedger) -> str:
    """The date of the risk assessments the first ranking in the ledger came from."""
    for item in ledger.items:
        if item.tool == "rank_operators" and isinstance(item.values, dict) and item.values.get("as_of"):
            return str(item.values["as_of"])
    return "unknown"


def run_brief(question: str, state: str, system: str, client: anthropic.Anthropic | None = None,
              tools: DomainTools | None = None) -> Brief:
    """Investigate, write the brief, check its citations, and when claims fail, write it once more with the failures.

    What still fails then is stripped into `removed_claims`. Pass `tools` to keep its ledger afterwards: without it,
    the brief opens the project's Neo4j for the run and the ledger goes with it. With no saved ranking for the state
    and system, it raises AgentFailed before it makes a client or any model call.
    """
    spend.guard(0.0, PURPOSE)
    if tools is None:
        with open_tools() as opened:
            return run_brief(question, state, system, client, opened)
    state, system = state.upper(), system.lower()
    if not tools.assessment_count(state, system):
        raise AgentFailed(f"No saved ranking for {state} {system}: run phmsa-kg backtest, then "
                          f"phmsa-kg rank --state {state} --system {system} --save")
    if client is None:
        client = make_client()
    ledger = tools.ledger
    trace = Trace(new_run_id(), PURPOSE, build_id=ledger.build_id)
    notes = investigate(question, state, system, tools, client, trace=trace)
    draft = write_brief(question, ledger, notes, client, trace=trace)
    failures = check_citations(draft, ledger)
    if failures:
        draft = write_brief(question, ledger, notes, client, failures, trace=trace)
        failures = check_citations(draft, ledger)
    return strip_failing(draft, failures, as_of=ranking_date(ledger), build_id=ledger.build_id)
