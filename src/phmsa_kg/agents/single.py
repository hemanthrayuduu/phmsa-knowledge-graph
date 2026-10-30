"""The single agent: one model investigates through the read-only tools, a second call writes the brief, and code
checks every claim against the evidence ledger before anyone sees it.

Every response's token usage is appended to `data/cache/llm-usage.jsonl` with its cost, and `run_brief` stops before
any call once the logged spend reaches STOP_AT, which keeps the project inside its $30 LLM budget.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import anthropic
import neo4j
from anthropic import beta_tool
from pydantic import ValidationError

from phmsa_kg import config
from phmsa_kg.agents.brief import Brief, BriefDraft, check_citations, strip_failing
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.agents.tools import DomainTools

MODEL = "claude-haiku-5-5"
INPUT_PRICE = 0.10 / 1_000_000  # dollars per input token (Haiku 5.5 list price)
OUTPUT_PRICE = 0.50 / 1_000_000  # dollars per output token
STOP_AT = 25.0  # dollars: no call is made once the log shows this much, so the $30 budget keeps a margin
USAGE_LOG = config.DATA_DIR / "cache" / "llm-usage.jsonl"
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


class BudgetExceeded(RuntimeError):
    """The logged LLM spend has reached STOP_AT."""


class AgentFailed(RuntimeError):
    """A model refused, ran out of tokens, or returned nothing usable."""


def logged_cost() -> float:
    """Dollars spent so far, the sum of the usage log."""
    if not USAGE_LOG.exists():
        return 0.0
    return sum(json.loads(line)["cost"] for line in USAGE_LOG.read_text().splitlines() if line.strip())


def check_budget() -> None:
    spent = logged_cost()
    if spent >= STOP_AT:
        raise BudgetExceeded(f"The usage log {USAGE_LOG} shows ${spent:.2f} spent, at or over the ${STOP_AT:.0f} stop "
                             "(the project's LLM budget is $30). No call was made.")


def log_usage(usage: Any, purpose: str) -> float:
    """Append one response's token counts and cost to the usage log. Returns the cost in dollars."""
    cost = usage.input_tokens * INPUT_PRICE + usage.output_tokens * OUTPUT_PRICE
    USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    entry = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "model": MODEL, "purpose": purpose,
             "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens, "cost": cost}
    with USAGE_LOG.open("a") as log:
        log.write(json.dumps(entry) + "\n")
    return cost


def make_client() -> anthropic.Anthropic:
    """The key from the environment or `.env` when there is one, else the SDK's own credential lookup."""
    key = config.anthropic_key()
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def build_id(driver: neo4j.Driver) -> str:
    """The id of the build the database holds."""
    with driver.session() as session:
        rows = session.run(BUILD).data()
    if not rows:
        raise AgentFailed("The database holds no build: run make build first.")
    return str(rows[0]["id"])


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


def investigate(question: str, state: str, system: str, tools: DomainTools, client: anthropic.Anthropic,
                max_iterations: int = 12) -> str:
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
        model=MODEL, max_tokens=16000, output_config={"effort": "medium"}, system=INVESTIGATOR_PROMPT,
        tools=[rank_operators, operator_profile, enforcement_history, cited_sections, section_text,
               operator_community, similar_operators],
        messages=[{"role": "user", "content": f"{question}\n\nState: {state}. System: {system} "
                                              f"({SYSTEM_NAMES[system]})."}],
        max_iterations=max_iterations)
    last = None
    for message in runner:  # one message for each turn of the loop
        log_usage(message.usage, "investigate")
        last = message
    if last is None:
        raise AgentFailed("The investigation made no request.")
    _check_stop(last.stop_reason, "investigation")
    return "".join(block.text for block in last.content if block.type == "text")


def write_brief(question: str, ledger: EvidenceLedger, notes: str, client: anthropic.Anthropic,
                failures: list[str] | None = None) -> BriefDraft:
    """The writer's structured draft. On a retry, `failures` are the claims that failed the citation check."""
    content = (f"Question: {question}\n\nInvestigator's notes:\n{notes}\n\nEvidence ledger (JSON):\n"
               + json.dumps([item.model_dump() for item in ledger.items]))
    if failures:
        content += ("\n\nThese claims failed the citation check. Fix each so that it states only what its cited "
                    "evidence shows, or drop it:\n" + "\n".join(f"- {failure}" for failure in failures))
    # `messages.create` and not `messages.parse`: parse raises on a truncated or refused reply before its usage can be
    # logged, and the usage log is all the spend guard reads.
    response = client.messages.create(
        model=MODEL, max_tokens=16000, system=WRITER_PROMPT, messages=[{"role": "user", "content": content}],
        output_config={"format": {"type": "json_schema", "schema": anthropic.transform_schema(BriefDraft)}})
    log_usage(response.usage, "brief")
    _check_stop(response.stop_reason, "brief")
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
    check_budget()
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
    notes = investigate(question, state, system, tools, client)
    draft = write_brief(question, ledger, notes, client)
    failures = check_citations(draft, ledger)
    if failures:
        draft = write_brief(question, ledger, notes, client, failures)
        failures = check_citations(draft, ledger)
    return strip_failing(draft, failures, as_of=ranking_date(ledger), build_id=ledger.build_id)
