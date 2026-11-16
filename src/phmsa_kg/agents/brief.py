"""The inspection brief and the answer to a general question, and the check that every claim in them is backed by the
evidence ledger.

A model writes a `BriefDraft`; `check_citations` tests each unit's header against the ranking in the ledger and each
reason and rule against the evidence it cites, and `strip_failing` moves what fails into `removed_claims` (a unit whose
header fails goes whole), so nobody reads a claim the ledger doesn't support. Caveats are not checked.

An `AnswerDraft` has claims and a structured result (what test 6 scores). `check_answer` runs the same claim checks
(`check_claims`), then tests the result against the evidence the passing claims cite; `strip_answer` removes what
fails. A claim that says a rule was violated without saying "alleged" fails: a citation in an enforcement case is an
allegation, and only a final order's outcome, in the cited evidence, can say more.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from phmsa_kg.agents.ledger import EvidenceItem, EvidenceLedger


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Reason(_Strict):
    text: str
    evidence: list[str]  # evidence IDs from the ledger


class RuleToCheck(_Strict):
    section: str  # a section number like 195.452, or the section's IRI
    why: str
    evidence: list[str]


class RankedUnit(_Strict):
    rank: int
    operator: str  # the operator's id
    operator_name: str
    reasons: list[Reason]
    rules_to_check: list[RuleToCheck]


class BriefDraft(_Strict):
    question: str
    ranking: list[RankedUnit]
    caveats: list[str]


class Brief(BriefDraft):
    as_of: str  # the date of the risk assessments the ranking comes from
    build_id: str
    removed_claims: list[str] = Field(default_factory=list)  # claims that failed the citation check, and why
    investigation: str | None = None  # the IRI it was saved under, once saved


class Claim(_Strict):
    text: str
    evidence: list[str]  # evidence IDs from the ledger


class AnswerResult(_Strict):
    """The structured part of an answer, which test 6 scores: the items of a list or a ranking (a ranking in rank
    order), a number, or yes or no."""
    kind: Literal["list", "number", "yes_no", "ranking"]
    items: list[str]
    value: float | bool | None


class AnswerDraft(_Strict):
    question: str
    claims: list[Claim]
    result: AnswerResult
    caveats: list[str]


class Answer(AnswerDraft):
    as_of: str  # the date the facts were read as of
    build_id: str
    removed_claims: list[str] = Field(default_factory=list)  # claims, or the result, that failed the check, and why
    investigation: str | None = None  # the IRI it was saved under, once saved


NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
SECTION_NUMBER = re.compile(r"\d+\.\d+")
# 195.452, 195.452(b)(1) and 49 CFR 195.452 look like rule references. One that the cited evidence names is a reference,
# not a figure; one that it doesn't stays a figure (193.7 miles), which must match a cited value like any other.
SECTION_REFERENCE = re.compile(r"(?:49\s*C\.?F\.?R\.?\s*)?(?<![\d.])(?P<number>19\d\.\d+)(?:\([A-Za-z0-9]+\))*")
# "per 1,000 mile-years" is the unit of the project's rates, so the 1,000 isn't a figure either.
RATE_UNIT = re.compile(r"\bper\s+1,?000\b", re.IGNORECASE)
CLAIM_KEY = re.compile(r"rank -?\d+ (?:reason|rule) \d+")  # how a reason's or a rule's failure line begins
ANSWER_KEY = re.compile(r"claim \d+")  # how an answer's claim's failure line begins
RESULT_LINE = "result "  # how the failure line of an answer's result begins
VIOLATED = re.compile(r"\bviolat", re.IGNORECASE)  # violated, violation, violates ...
ALLEGED = re.compile(r"\balleged", re.IGNORECASE)  # alleged, allegedly
CATEGORY = re.compile(r"\bviolation\s+categor(?:y|ies)\b", re.IGNORECASE)  # PHMSA's name for a kind of violation
FINAL_ORDER = re.compile(r"\bfinal\s+order", re.IGNORECASE)
NOT_ALLEGED = ('says a rule was violated without saying "alleged": a citation in an enforcement case is an '
               "allegation, and only a final order's outcome in the cited evidence can say more")


def _leaves(value: Any) -> Iterator[int | float | str]:
    if isinstance(value, dict):
        for inner in value.values():
            yield from _leaves(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _leaves(inner)
    elif isinstance(value, (int, float, str)) and not isinstance(value, bool):
        yield value


def claim_numbers(text: str, items: list[EvidenceItem]) -> list[str]:
    """The figures in a claim, commas removed, without the rate unit's 1,000 and the rule references `items` name."""

    def reference(found: re.Match[str]) -> str:
        return " " if _section_found(found.group("number"), items) else found.group("number")

    text = SECTION_REFERENCE.sub(reference, RATE_UNIT.sub(" ", text))
    return [found.replace(",", "") for found in NUMBER.findall(text)]


def evidence_numbers(items: list[EvidenceItem]) -> list[Decimal]:
    numbers: list[Decimal] = []
    for item in items:
        for leaf in _leaves(item.values):
            if isinstance(leaf, str):
                numbers += [Decimal(found.replace(",", "")) for found in NUMBER.findall(leaf)]
            elif math.isfinite(leaf):  # NaN and infinity are not figures
                numbers.append(Decimal(str(leaf)))
    return numbers


def _matches(claimed: str, value: Decimal) -> bool:
    """True when the evidence value, rounded to as many decimal places as the claim states, is the claimed number.

    A value too large to carry that many places (more than Decimal's 28 digits) is no match, not an error."""
    places = len(claimed.split(".")[1]) if "." in claimed else 0
    try:
        return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP) == Decimal(claimed)
    except InvalidOperation:
        return False


def _section_found(section: str, items: list[EvidenceItem]) -> bool:
    strings = [source for item in items for source in item.sources]
    strings += [leaf for item in items for leaf in _leaves(item.values) if isinstance(leaf, str)]
    if section.startswith(("http://", "https://")):
        return section in strings
    found = SECTION_NUMBER.search(section)  # 195.452(b) is cited as part of section 195.452
    if not found:
        return False
    number = re.compile(rf"(?<![\d.]){re.escape(found.group(0))}(?!\d)")
    return any(number.search(text) for text in strings)


def _outcome_held(items: list[EvidenceItem]) -> bool:
    """True when the cited evidence holds a final order's outcome: an `outcome` value (Task 12's order outcomes)."""
    def outcomes(value: Any) -> Iterator[Any]:
        if isinstance(value, dict):
            for key, inner in value.items():
                if key == "outcome" and inner:
                    yield inner
                yield from outcomes(inner)
        elif isinstance(value, list):
            for inner in value:
                yield from outcomes(inner)

    return any(True for item in items for _ in outcomes(item.values))


def _says_violated(text: str, items: list[EvidenceItem]) -> bool:
    """True when a claim says a rule was violated without calling it alleged, and isn't a final order's outcome that
    the cited evidence holds."""
    if not VIOLATED.search(CATEGORY.sub(" ", text)) or ALLEGED.search(text):
        return False
    return not (FINAL_ORDER.search(text) and _outcome_held(items))


def _problems(text: str, evidence: list[str], section: str | None, ledger: EvidenceLedger) -> list[str]:
    if not evidence:
        return ["cites no evidence"]
    items = [ledger.get(evidence_id) for evidence_id in evidence]
    unknown = [evidence_id for evidence_id, item in zip(evidence, items) if item is None]
    if unknown:
        return [f"{', '.join(unknown)} is not in the ledger"]
    held = [item for item in items if item is not None]
    cited = ", ".join(evidence)
    problems = [NOT_ALLEGED] if _says_violated(text, held) else []
    values = evidence_numbers(held)
    for claimed in claim_numbers(text, held):
        if not any(_matches(claimed, value) for value in values):
            problems.append(f"the number {claimed} is in none of the values of {cited}")
    if section is not None and not _section_found(section, held):
        problems.append(f"the section {section} is in neither the sources nor the values of {cited}")
    return problems


def _unit_label(unit: RankedUnit) -> str:
    """How a failure line names a unit, so `strip_failing` can find the unit's line again."""
    return f'rank {unit.rank} unit "{unit.operator_name} (operator {unit.operator})"'


def _same_name(left: object, right: str) -> bool:
    """Operator names compare without regard to case or the spacing between words."""
    return " ".join(str(left or "").split()).casefold() == " ".join(right.split()).casefold()


def _ranked_units(ledger: EvidenceLedger) -> list[dict]:
    """Every unit row of every rank_operators result in the ledger."""
    return [row for item in ledger.items if item.tool == "rank_operators" and isinstance(item.values, dict)
            for row in item.values.get("units", []) if isinstance(row, dict)]


def _header_problems(unit: RankedUnit, rows: list[dict], ranks: Counter[int]) -> list[str]:
    """What is wrong with a unit's header: an operator, a name or a rank that no unit row of the ranking has, or a rank
    another unit has too. The operator is its id or its IRI."""
    problems = []
    operator = unit.operator.strip()
    if ranks[unit.rank] > 1:
        problems.append(f"rank {unit.rank} is used by {ranks[unit.rank]} units")
    if not rows:
        return problems + ["the ledger holds no rank_operators result to check the unit against"]
    ours = [row for row in rows if operator in (str(row.get("operator_id")), row.get("operator_iri"))]
    named = [row for row in ours if _same_name(row.get("operator"), unit.operator_name)]
    if not ours:
        problems.append(f"operator {operator} is in no rank_operators result")
    elif not named:
        names = " or ".join(sorted({f'"{row.get("operator")}"' for row in ours}))
        problems.append(f'the ranking names operator {operator} {names}, not "{unit.operator_name}"')
    elif not any(row.get("rank") == unit.rank for row in named):
        found = " or ".join(sorted({str(row.get("rank")) for row in named}))
        problems.append(f"the ranking puts operator {operator} at rank {found}, not {unit.rank}")
    return problems


def check_claims(claims: Sequence[Claim | Reason | RuleToCheck], ledger: EvidenceLedger,
                 label: str = "claim") -> list[str]:
    """One line for each claim the ledger doesn't back, like `claim 2 "its text": what is wrong`. A claim must cite
    evidence IDs the ledger holds, its figures must be in the cited values, a rule's section must be in the cited
    sources or values, and a violation must be called alleged. A brief's reasons and rules are claims too."""
    failures = []
    for number, claim in enumerate(claims, 1):
        if isinstance(claim, RuleToCheck):
            problems, shown = _problems(claim.why, claim.evidence, claim.section, ledger), f"{claim.section}: {claim.why}"
        else:
            problems, shown = _problems(claim.text, claim.evidence, None, ledger), claim.text
        if problems:
            failures.append(f'{label} {number} "{shown}": {"; ".join(problems)}')
    return failures


def check_citations(brief: BriefDraft, ledger: EvidenceLedger) -> list[str]:
    """One line for each unit header, reason or rule the ledger doesn't back, naming its rank and its place in the
    unit. A unit's header must match a unit row of a rank_operators result in the ledger, and no two units may share a
    rank. The caveats aren't checked."""
    failures = []
    rows = _ranked_units(ledger)
    ranks = Counter(unit.rank for unit in brief.ranking)
    for unit in brief.ranking:
        problems = _header_problems(unit, rows, ranks)
        if problems:
            failures.append(f'{_unit_label(unit)}: {"; ".join(problems)}')
        failures += check_claims(unit.reasons, ledger, f"rank {unit.rank} reason")
        failures += check_claims(unit.rules_to_check, ledger, f"rank {unit.rank} rule")
    return failures


def _plain_text(text: str) -> str:
    return " ".join(text.split()).casefold()


def _item_found(item: str, cited: list[EvidenceItem]) -> bool:
    """True when the cited evidence names a result's item: as a number among its values, as a rule section, or as one
    of its texts or sources, ignoring case and spacing."""
    wanted = item.strip()
    if NUMBER.fullmatch(wanted.replace(",", "")):
        return any(_matches(wanted.replace(",", ""), value) for value in evidence_numbers(cited))
    if SECTION_REFERENCE.fullmatch(wanted) and _section_found(wanted, cited):
        return True
    texts = [leaf for item_ in cited for leaf in _leaves(item_.values) if isinstance(leaf, str)]
    texts += [source for item_ in cited for source in item_.sources]
    return any(_plain_text(text) == _plain_text(wanted) for text in texts)


def _result_label(result: AnswerResult) -> str:
    shown = ", ".join(result.items) if result.items else "" if result.value is None else str(result.value)
    return f'{RESULT_LINE}"{result.kind}: {shown}"'


def check_answer(answer: AnswerDraft, ledger: EvidenceLedger) -> list[str]:
    """`check_claims` on the answer's claims, then a line for the result when the evidence of the claims that pass
    doesn't back it: each item must be named there, and a number must be among its values. A yes or no needs a
    passing claim."""
    failures = check_claims(answer.claims, ledger)
    failed = {key.group(0) for line in failures if (key := ANSWER_KEY.match(line))}
    passing = [claim for number, claim in enumerate(answer.claims, 1) if f"claim {number}" not in failed]
    cited = [item for claim in passing for evidence_id in dict.fromkeys(claim.evidence)
             if (item := ledger.get(evidence_id)) is not None]
    result, problems = answer.result, []
    if not result.items and result.value is None:
        return failures  # an empty result says nothing that needs backing
    if not cited:
        problems.append("no claim that passes the check backs it")
    else:
        problems += [f"the item {item} is in none of the evidence its claims cite" for item in result.items
                     if not _item_found(item, cited)]
        if isinstance(result.value, (int, float)) and not isinstance(result.value, bool):
            claimed = format(Decimal(repr(float(result.value))).normalize(), "f")
            if not any(_matches(claimed, value) for value in evidence_numbers(cited)):
                problems.append(f"the number {claimed} is in none of the values its claims cite")
    if problems:
        failures.append(f"{_result_label(result)}: {'; '.join(problems)}")
    return failures


def strip_answer(draft: AnswerDraft, failures: list[str], **meta: str) -> Answer:
    """The draft without the claims named in `failures`, and with an empty result when its line is there. What is
    removed moves to `removed_claims`."""
    failed = {key.group(0): line for line in failures if (key := ANSWER_KEY.match(line))}
    claims = [claim for number, claim in enumerate(draft.claims, 1) if f"claim {number}" not in failed]
    removed = [failed[f"claim {number}"] for number in range(1, len(draft.claims) + 1) if f"claim {number}" in failed]
    result = draft.result
    result_line = next((line for line in failures if line.startswith(RESULT_LINE)), None)
    if result_line is not None:
        removed.append(result_line)
        result = AnswerResult(kind=result.kind, items=[], value=None)
    return Answer(question=draft.question, claims=claims, result=result, caveats=draft.caveats,
                  removed_claims=removed, **meta)


def strip_failing(draft: BriefDraft, failures: list[str], **meta: str) -> Brief:
    """The draft without the reasons and rules named in `failures`, and without any unit whose header they name. What
    is removed moves to `removed_claims`: one line for a whole unit, and one for each reason or rule."""
    failed = {key.group(0): line for line in failures if (key := CLAIM_KEY.match(line))}
    removed: list[str] = []
    ranking = []
    for unit in draft.ranking:
        header = next((line for line in failures if line.startswith(f"{_unit_label(unit)}:")), None)
        if header is not None:
            removed.append(header)
            continue
        reasons, rules = [], []
        for number, reason in enumerate(unit.reasons, 1):
            line = failed.get(f"rank {unit.rank} reason {number}")
            if line is None:
                reasons.append(reason)
            else:
                removed.append(line)
        for number, rule in enumerate(unit.rules_to_check, 1):
            line = failed.get(f"rank {unit.rank} rule {number}")
            if line is None:
                rules.append(rule)
            else:
                removed.append(line)
        ranking.append(unit.model_copy(update={"reasons": reasons, "rules_to_check": rules}))
    return Brief(question=draft.question, ranking=ranking, caveats=draft.caveats, removed_claims=removed, **meta)


def render_markdown(brief: Brief, ledger: EvidenceLedger | None = None) -> str:
    """The brief as Markdown. With the ledger, an appendix lists the tool, arguments and sources of every cited item."""
    cited: list[str] = []
    lines = ["# Inspection brief", "", brief.question, "",
             (f"Risk assessments as of {brief.as_of}, graph build {brief.build_id}. "
              "Every cited rule is an alleged violation, not a finding."), ""]
    for unit in brief.ranking:
        lines += [f"## {unit.rank}. {unit.operator_name} (operator {unit.operator})", ""]
        if unit.reasons:
            lines += ["Why this unit:", ""]
            lines += [f"- {reason.text} [{', '.join(reason.evidence)}]" for reason in unit.reasons] + [""]
        if unit.rules_to_check:
            lines += ["Rules to check (alleged violations):", ""]
            lines += [f"- {rule.section}: {rule.why} [{', '.join(rule.evidence)}]" for rule in unit.rules_to_check]
            lines += [""]
        cited += [evidence_id for reason in unit.reasons for evidence_id in reason.evidence]
        cited += [evidence_id for rule in unit.rules_to_check for evidence_id in rule.evidence]
    if brief.caveats:
        lines += ["## Caveats", ""] + [f"- {caveat}" for caveat in brief.caveats] + [""]
    if brief.removed_claims:
        lines += ["## Removed claims", "", "These failed the citation check and are not part of the brief:", ""]
        lines += [f"- {claim}" for claim in brief.removed_claims] + [""]
    if ledger is not None:
        lines += ["## Evidence", ""]
        for evidence_id in dict.fromkeys(cited):
            item = ledger.get(evidence_id)
            if item is None:
                lines += [f"- {evidence_id}: not in the ledger", ""]
                continue
            lines += [f"### {evidence_id}: {item.tool}", "", f"- arguments: `{json.dumps(item.arguments)}`",
                      f"- build: {item.build_id}, retrieved {item.retrieved_at}"]
            lines += [f"- source: {source}" for source in item.sources] + [""]
    return "\n".join(lines).rstrip() + "\n"


def render_answer_markdown(answer: Answer, ledger: EvidenceLedger | None = None) -> str:
    """The answer as Markdown. With the ledger, an appendix lists the tool, arguments and sources of every cited item."""
    note = (f"Facts as of {answer.as_of}, graph build {answer.build_id}. Every cited rule is an alleged violation, "
            "not a finding.")
    lines = ["# Answer", "", answer.question, "", note, ""]
    shown = ", ".join(answer.result.items) if answer.result.items else (
        "none" if answer.result.value is None else str(answer.result.value))
    lines += [f"**Result ({answer.result.kind}):** {shown}", ""]
    if answer.claims:
        lines += ["## Why", ""] + [f"- {claim.text} [{', '.join(claim.evidence)}]" for claim in answer.claims] + [""]
    if answer.caveats:
        lines += ["## Caveats", ""] + [f"- {caveat}" for caveat in answer.caveats] + [""]
    if answer.removed_claims:
        lines += ["## Removed claims", "", "These failed the citation check and are not part of the answer:", ""]
        lines += [f"- {claim}" for claim in answer.removed_claims] + [""]
    if ledger is not None:
        lines += ["## Evidence", ""]
        for evidence_id in dict.fromkeys(e for claim in answer.claims for e in claim.evidence):
            item = ledger.get(evidence_id)
            if item is None:
                lines += [f"- {evidence_id}: not in the ledger", ""]
                continue
            lines += [f"### {evidence_id}: {item.tool}", "", f"- arguments: `{json.dumps(item.arguments)}`",
                      f"- build: {item.build_id}, retrieved {item.retrieved_at}"]
            lines += [f"- source: {source}" for source in item.sources] + [""]
    return "\n".join(lines).rstrip() + "\n"
