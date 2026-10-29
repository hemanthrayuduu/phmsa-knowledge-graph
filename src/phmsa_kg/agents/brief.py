"""The inspection brief, and the check that every claim in it is backed by the evidence ledger.

A model writes a `BriefDraft`; `check_citations` tests each reason and each rule against the evidence it cites, and
`strip_failing` moves what fails into `removed_claims`, so nobody reads a claim the ledger doesn't support.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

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


NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
SECTION_NUMBER = re.compile(r"\d+\.\d+")
# 195.452, 195.452(b)(1) and 49 CFR 195.452 look like rule references. One that the cited evidence names is a reference,
# not a figure; one that it doesn't stays a figure (193.7 miles), which must match a cited value like any other.
SECTION_REFERENCE = re.compile(r"(?:49\s*C\.?F\.?R\.?\s*)?(?<![\d.])(?P<number>19\d\.\d+)(?:\([A-Za-z0-9]+\))*")
# "per 1,000 mile-years" is the unit of the project's rates, so the 1,000 isn't a figure either.
RATE_UNIT = re.compile(r"\bper\s+1,?000\b", re.IGNORECASE)
CLAIM_KEY = re.compile(r"rank \d+ (?:reason|rule) \d+")  # how a failure line begins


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
    """True when the evidence value, rounded to as many decimal places as the claim states, is the claimed number."""
    places = len(claimed.split(".")[1]) if "." in claimed else 0
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP) == Decimal(claimed)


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


def _problems(text: str, evidence: list[str], section: str | None, ledger: EvidenceLedger) -> list[str]:
    if not evidence:
        return ["cites no evidence"]
    items = [ledger.get(evidence_id) for evidence_id in evidence]
    unknown = [evidence_id for evidence_id, item in zip(evidence, items) if item is None]
    if unknown:
        return [f"{', '.join(unknown)} is not in the ledger"]
    held = [item for item in items if item is not None]
    cited = ", ".join(evidence)
    problems = []
    values = evidence_numbers(held)
    for claimed in claim_numbers(text, held):
        if not any(_matches(claimed, value) for value in values):
            problems.append(f"the number {claimed} is in none of the values of {cited}")
    if section is not None and not _section_found(section, held):
        problems.append(f"the section {section} is in neither the sources nor the values of {cited}")
    return problems


def check_citations(brief: BriefDraft, ledger: EvidenceLedger) -> list[str]:
    """One line for each reason or rule the ledger doesn't back, naming its rank and its place in the unit."""
    failures = []
    for unit in brief.ranking:
        for number, reason in enumerate(unit.reasons, 1):
            problems = _problems(reason.text, reason.evidence, None, ledger)
            if problems:
                failures.append(f'rank {unit.rank} reason {number} "{reason.text}": {"; ".join(problems)}')
        for number, rule in enumerate(unit.rules_to_check, 1):
            problems = _problems(rule.why, rule.evidence, rule.section, ledger)
            if problems:
                failures.append(f'rank {unit.rank} rule {number} "{rule.section}: {rule.why}": {"; ".join(problems)}')
    return failures


def strip_failing(draft: BriefDraft, failures: list[str], **meta: str) -> Brief:
    """The draft without the reasons and rules named in `failures`, which move to `removed_claims`."""
    failed = {key.group(0): line for line in failures if (key := CLAIM_KEY.match(line))}
    removed: list[str] = []
    ranking = []
    for unit in draft.ranking:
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
