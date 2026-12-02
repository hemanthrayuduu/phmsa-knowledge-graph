"""The inspection brief and the answer to a general question, and the check that every claim in them is backed by the
evidence ledger.

A model writes a `BriefDraft`; `check_citations` tests each unit's header against the ranking in the ledger, each
reason and rule against the evidence it cites, and each caveat against the whole ledger (a caveat cites nothing), and
`strip_failing` moves what fails into `removed_claims` (a unit whose header fails goes whole), so nobody reads a claim
the ledger doesn't support.

An `AnswerDraft` has claims and a structured result (what test 6 scores). `check_answer` runs the same claim checks
(`check_claims`), then tests the result against the evidence the passing claims cite, then the caveats; `strip_answer`
removes what fails. `check_saved` runs them again on a result about to be saved, against the ledger saved with it.

The rules:
- A figure in a claim is matched only against numbers: the int and float values of the items the claim cites, and
  their strings that are a number and nothing else (`1,234.5`), never digits inside a date, an IRI or a sentence. It
  matches when the value, rounded to as many decimal places as the claim writes, is the claim's number; with a percent
  sign, the value times 100 may match too (`36%` is 0.36 or 36, `36` is not 0.36). An ISO date in a claim must be one
  of the cited string values (or begin one, before a `T`). The rate unit's 1,000 and the rule sections the cited items
  name are not figures.
- A claim that says a rule was violated fails unless "alleged" or "allegedly" is within 5 words of each violation
  word, in the same clause: a citation in an enforcement case is an allegation. Only a final order's outcome, in the
  cited evidence, can say more, and only the outcome of the one record the
  claim names (its section number, citation or IRI): "upheld" or "found a violation" needs `upheld`, "withdrawn" or
  "dismissed" needs `withdrawn` (any inflection, none negated within 3 words), and any other wording or pairing, or a
  claim naming no single record, fails.
"""

from __future__ import annotations

import bisect
import json
import math
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, ValidationError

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


FIGURE = re.compile(r"(?P<number>\d[\d,]*(?:\.\d+)?)(?P<percent>\s?%)?")  # a figure in a claim, and its percent sign
WHOLE_NUMBER = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")  # a string value that is a number and nothing else
DATE = re.compile(r"(?<![\d-])\d{4}-\d{2}-\d{2}(?![\d-])")  # a date in a claim is matched as a date, not as figures
SECTION_NUMBER = re.compile(r"\d+\.\d+")
# 195.452, 195.452(b)(1) and 49 CFR 195.452 look like rule references. One that the cited evidence names is a reference,
# not a figure; one that it doesn't stays a figure (193.7 miles), which must match a cited value like any other.
SECTION_REFERENCE = re.compile(r"(?:49\s*C\.?F\.?R\.?\s*)?(?<![\d.])(?P<number>19\d\.\d+)(?:\([A-Za-z0-9]+\))*")
# "per 1,000 mile-years" is the unit of the project's rates, so the 1,000 isn't a figure either.
RATE_UNIT = re.compile(r"\bper\s+1,?000\b", re.IGNORECASE)
# An evidence ID written in a claim, "(E1)", is not the figure 1.
EVIDENCE_ID = re.compile(r"\bE\d+\b")
# A short label that the cited evidence holds as a string, like the decades "pre-1940" and "1940s": one word with a digit
# and a letter or hyphen, and not a number, a date or an IRI. Written whole in a claim, it is a label, not a figure.
LABEL = re.compile(r"(?=[^\s/:]*\d)(?=[^\s/:]*[A-Za-z-])[^\s/:]{2,40}")
CLAIM_KEY = re.compile(r"rank -?\d+ (?:reason|rule) \d+")  # how a reason's or a rule's failure line begins
ANSWER_KEY = re.compile(r"claim \d+")  # how an answer's claim's failure line begins
CAVEAT_KEY = re.compile(r"caveat \d+")  # how a caveat's failure line begins
RESULT_LINE = "result "  # how the failure line of an answer's result begins
# The words that say a rule was broken. "violation category" is PHMSA's name for a kind of violation, not one.
VIOLATION = re.compile(r"\b(?:violat\w*\b(?!\s+categor)|breach\w*|contraven\w*|infractions?|non-?\s?complian(?:ce|t)"
                       r"|fail(?:s|ed|ing)?\s+to\s+comply|failure\s+to\s+comply)\b", re.IGNORECASE)
ALLEGED = re.compile(r"\balleged(?:ly)?\b", re.IGNORECASE)
ALLEGED_WITHIN = 5  # words before or after a violation word
WORD = re.compile(r"[^\W_](?:[\w.'\u2019-]*[^\W_])?")  # 195.452, non-compliance and isn't are one word each
ASIDE = re.compile(r"[(\[]([^()\[\]]*)[)\]]")  # a parenthesis or a bracket: a clause of its own
# Where a clause ends: a sentence's end, a semicolon, a dash, or a parenthesis or bracket left unclosed.
CLAUSE_END = re.compile(r"(?<=[.!?])\s+|[;()\[\]\u2013\u2014]|\s--?\s")
FINAL_ORDER = re.compile(r"\bfinal\s+order", re.IGNORECASE)
# What a claim can state about a final order. "found" counts only directly before a violation word (found a violation).
STATED = re.compile(r"\b(?:(?P<upheld>uphold(?:s|ing)?|upheld)|(?P<withdrawn>withdraw(?:s|n|ing)?|withdrew"
                    r"|dismiss(?:es|ed|ing)?)|(?P<found>found)(?=\s+(?:(?:an?|the|any)\s+)?" + VIOLATION.pattern[2:-2]
                    + r"))\b", re.IGNORECASE)
NEGATION = re.compile(r"^(?:no|not|never|cannot)$|n['\u2019]t$", re.IGNORECASE)
NEGATION_WITHIN = 3  # words before a stated outcome
NOT_ALLEGED = ('says a rule was violated without "alleged" within 5 words of the violation, in the same clause: a '
               "citation in an enforcement case is an allegation, and only a final order's outcome in the cited "
               "evidence can say more")
YES = re.compile(r"\byes\b", re.IGNORECASE)
AFFIRMS = re.compile(r"\b(?:is|are|was|were|has|have|had|does|do|did)\b", re.IGNORECASE)
NEGATES = re.compile(r"\b(?:no|not|never|cannot)\b|n['\u2019]t\b", re.IGNORECASE)


def _leaves(value: Any) -> Iterator[int | float | str]:
    if isinstance(value, dict):
        for inner in value.values():
            yield from _leaves(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _leaves(inner)
    elif isinstance(value, (int, float, str)) and not isinstance(value, bool):
        yield value


class Figure(NamedTuple):
    number: str  # as the claim writes it, commas removed
    percent: bool  # written with a percent sign

    def __str__(self) -> str:
        return self.number + ("%" if self.percent else "")


def _strings(items: list[EvidenceItem]) -> list[str]:
    return [leaf for item in items for leaf in _leaves(item.values) if isinstance(leaf, str)]


def _without_labels(text: str, held: list[str]) -> str:
    """`text` with each label that `held` holds, written whole (any case), blanked out."""
    for label in sorted({value for value in held if LABEL.fullmatch(value) and not WHOLE_NUMBER.fullmatch(value)
                         and not DATE.fullmatch(value)}, key=len, reverse=True):
        text = re.sub(rf"(?<![\w-]){re.escape(label)}(?![\w-])", " ", text, flags=re.IGNORECASE)
    return text


def claim_figures(text: str, items: list[EvidenceItem]) -> tuple[list[Figure], list[str]]:
    """The figures in a claim, and the ISO dates it writes that none of `items` holds as a value. Not figures: the
    dates, the rate unit's 1,000, the rule references `items` name, the labels they hold (a decade like 1940s) and the
    evidence IDs."""
    held = _strings(items)
    missing = [day for day in DATE.findall(text)
               if not any(value == day or value.startswith(f"{day}T") for value in held)]

    def reference(found: re.Match[str]) -> str:
        return " " if _section_found(found.group("number"), items) else found.group("number")

    text = _without_labels(EVIDENCE_ID.sub(" ", DATE.sub(" ", text)), held)
    text = SECTION_REFERENCE.sub(reference, RATE_UNIT.sub(" ", text))
    return [Figure(found["number"].replace(",", ""), bool(found["percent"])) for found in FIGURE.finditer(text)], missing


def evidence_numbers(items: list[EvidenceItem]) -> list[Decimal]:
    """The numbers of `items`: their int and float values, and the strings that are a number and nothing else. No
    digits from inside a date, an IRI, an ID or a sentence."""
    numbers: list[Decimal] = []
    for item in items:
        for leaf in _leaves(item.values):
            if isinstance(leaf, str):
                if WHOLE_NUMBER.fullmatch(leaf.strip()):
                    numbers.append(Decimal(leaf.strip().replace(",", "")))
            elif math.isfinite(leaf):  # NaN and infinity are not figures
                numbers.append(Decimal(str(leaf)))
    return numbers


def _matches(claimed: str, value: Decimal, percent: bool = False) -> bool:
    """True when the evidence value, rounded to as many decimal places as the claim states, is the claimed number. A
    claim with a percent sign may also match the value times 100: 36% is 0.36, and 36% is 36.

    A value too large to carry that many places (more than Decimal's 28 digits) is no match, not an error."""
    places = len(claimed.split(".")[1]) if "." in claimed else 0
    for candidate in (value, value * 100) if percent else (value,):
        try:
            if candidate.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP) == Decimal(claimed):
                return True
        except InvalidOperation:
            continue
    return False


def _section_found(section: str, items: list[EvidenceItem]) -> bool:
    strings = [source for item in items for source in item.sources] + _strings(items)
    if section.startswith(("http://", "https://")):
        return section in strings
    found = SECTION_NUMBER.search(section)  # 195.452(b) is cited as part of section 195.452
    if not found:
        return False
    number = re.compile(rf"(?<![\d.]){re.escape(found.group(0))}(?!\d)")
    return any(number.search(text) for text in strings)


def _outcome_records(items: list[EvidenceItem]) -> list[tuple[str, str]]:
    """The (record key, outcome) pairs of the cited evidence: each non-empty `outcome` value, lower-cased, with the
    section number, violation IRI, citation or IRI of the record that holds it (an outcome inside a section's
    `order_outcomes` belongs to that section)."""
    pairs: list[tuple[str, str]] = []

    def keys_of(value: dict) -> list[str]:
        return [value[key].strip() for key in ("number", "violation", "citation", "iri")
                if isinstance(value.get(key), str) and value[key].strip()]

    def walk(value: Any, keys: list[str]) -> None:
        if isinstance(value, dict):
            keys = keys_of(value) or keys
            outcome = value.get("outcome")
            if isinstance(outcome, str) and outcome.strip():
                pairs.extend((key, outcome.strip().lower()) for key in keys)
            for inner in value.values():
                walk(inner, keys)
        elif isinstance(value, list):
            for inner in value:
                walk(inner, keys)

    for item in items:
        walk(item.values, [])
    return pairs


def _names(key: str, text: str) -> bool:
    """True when the text names the record `key`: as a whole (a section number is not part of a longer number)."""
    return re.search(rf"(?<![\w.]){re.escape(key)}(?![\w]|\.\d)", text, re.IGNORECASE) is not None


def _stated(text: str) -> set[str] | None:
    """The outcomes a claim states (`upheld`, `withdrawn`); None when a stated word is negated (within
    NEGATION_WITHIN words before it)."""
    words = [(found.start(), found.group(0)) for found in WORD.finditer(text)]
    stated: set[str] = set()
    for found in STATED.finditer(text):
        before = [word for start, word in words if start < found.start()][-NEGATION_WITHIN:]
        if any(NEGATION.search(word) for word in before):
            return None
        stated.add("upheld" if found.group("found") or found.group("upheld") else "withdrawn")
    return stated


def _outcome_matches(text: str, items: list[EvidenceItem]) -> bool:
    """True when the claim names one record of the cited evidence and states that record's own outcome: "upheld" or
    "found a violation" needs `upheld`, "withdrawn" or "dismissed" needs `withdrawn` (any inflection; a negated word
    fails). A claim naming no record, or several, or a record with another outcome, fails."""
    stated = _stated(text)
    if not stated:
        return False
    pairs = _outcome_records(items)
    named = {key for key, _ in pairs if _names(key, text)}
    if len(named) != 1:
        return False
    (key,) = named
    return stated <= {outcome for held, outcome in pairs if held == key}


def _clauses(text: str) -> list[str]:
    """A claim's clauses: its sentences, split again at semicolons and dashes, with each parenthesis or bracket a clause
    of its own (the text around one stays one clause)."""
    asides: list[str] = []

    def aside(found: re.Match[str]) -> str:
        asides.append(found.group(1))
        return " "

    count = 1
    while count:  # the innermost first, so nested ones come out too
        text, count = ASIDE.subn(aside, text)
    return [clause for piece in (text, *asides) for clause in CLAUSE_END.split(piece)]


def _unalleged(clause: str) -> bool:
    """True when a violation word in the clause has no "alleged" or "allegedly" within ALLEGED_WITHIN words of it."""
    starts = [found.start() for found in WORD.finditer(clause)]

    def word(position: int) -> int:
        return bisect.bisect_right(starts, position) - 1

    alleged = [word(found.start()) for found in ALLEGED.finditer(clause)]
    for found in VIOLATION.finditer(clause):
        first, last = word(found.start()), word(found.end() - 1)
        if not any(first - ALLEGED_WITHIN <= at <= last + ALLEGED_WITHIN for at in alleged):
            return True
    return False


def _says_violated(text: str, items: list[EvidenceItem]) -> bool:
    """True when a claim says a rule was violated without calling it alleged beside the violation, and isn't a final
    order's outcome that the cited evidence holds."""
    if not any(_unalleged(clause) for clause in _clauses(text)):
        return False
    return not (FINAL_ORDER.search(text) and _outcome_matches(text, items))


def _text_problems(text: str, items: list[EvidenceItem], cited: str, orders: list[EvidenceItem]) -> list[str]:
    """What is wrong with a text against `items` (named `cited` in the lines): a violation not called alleged (unless
    `orders` holds a final order's outcome), a date none of them holds, a figure none of their numbers matches."""
    problems = [NOT_ALLEGED] if _says_violated(text, orders) else []
    figures, missing = claim_figures(text, items)
    problems += [f"the date {day} is in none of the values of {cited}" for day in missing]
    values = evidence_numbers(items)
    for figure in figures:
        if not any(_matches(figure.number, value, figure.percent) for value in values):
            problems.append(f"the number {figure} is in none of the values of {cited}")
    return problems


def _problems(text: str, evidence: list[str], section: str | None, ledger: EvidenceLedger) -> list[str]:
    if not evidence:
        return ["cites no evidence"]
    items = [ledger.get(evidence_id) for evidence_id in evidence]
    unknown = [evidence_id for evidence_id, item in zip(evidence, items) if item is None]
    if unknown:
        return [f"{', '.join(unknown)} is not in the ledger"]
    held = [item for item in items if item is not None]
    cited = ", ".join(evidence)
    problems = _text_problems(text, held, cited, held)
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


def check_caveats(caveats: Sequence[str], ledger: EvidenceLedger) -> list[str]:
    """One line for each caveat, like `caveat 2 "its text": what is wrong`, that calls a violation anything but alleged
    or writes a figure or a date the ledger doesn't hold. A caveat cites no evidence, so its figures are matched against
    every item of the ledger, and no final order's outcome excuses its violation."""
    failures = []
    for number, caveat in enumerate(caveats, 1):
        problems = _text_problems(caveat, ledger.items, "the ledger", [])
        if problems:
            failures.append(f'caveat {number} "{caveat}": {"; ".join(problems)}')
    return failures


def _kept_caveats(caveats: list[str], failures: list[str]) -> tuple[list[str], list[str]]:
    """The caveats that `failures` doesn't name, and the failure lines of those it does."""
    failed = {key.group(0): line for line in failures if (key := CAVEAT_KEY.match(line))}
    kept = [caveat for number, caveat in enumerate(caveats, 1) if f"caveat {number}" not in failed]
    return kept, [failed[f"caveat {number}"] for number in range(1, len(caveats) + 1) if f"caveat {number}" in failed]


def check_citations(brief: BriefDraft, ledger: EvidenceLedger) -> list[str]:
    """One line for each unit header, reason, rule or caveat the ledger doesn't back, naming its rank and its place in
    the unit, or the caveat's number. A unit's header must match a unit row of a rank_operators result in the ledger,
    and no two units may share a rank."""
    failures = []
    rows = _ranked_units(ledger)
    ranks = Counter(unit.rank for unit in brief.ranking)
    for unit in brief.ranking:
        problems = _header_problems(unit, rows, ranks)
        if problems:
            failures.append(f'{_unit_label(unit)}: {"; ".join(problems)}')
        failures += check_claims(unit.reasons, ledger, f"rank {unit.rank} reason")
        failures += check_claims(unit.rules_to_check, ledger, f"rank {unit.rank} rule")
    return failures + check_caveats(brief.caveats, ledger)


def _plain_text(text: str) -> str:
    return " ".join(text.split()).casefold()


def _item_found(item: str, cited: list[EvidenceItem]) -> bool:
    """True when the cited evidence names a result's item: a figure as one of its numbers (by the claims' rule), a rule
    section, or one of its texts or sources, ignoring case and spacing."""
    wanted = item.strip()
    figure = FIGURE.fullmatch(wanted)
    if figure and any(_matches(figure["number"].replace(",", ""), value, bool(figure["percent"]))
                      for value in evidence_numbers(cited)):
        return True
    if SECTION_REFERENCE.fullmatch(wanted) and _section_found(wanted, cited):  # 195.452, named in a source
        return True
    texts = _strings(cited) + [source for item_ in cited for source in item_.sources]
    return any(_plain_text(text) == _plain_text(wanted) for text in texts)


def _states(text: str, value: bool) -> bool:
    """True when a claim reads as that answer: yes when it says "yes", or "is" (or are, was, has, did ...) without a
    negation; no when it says "no", "not", "never" or "n't"."""
    if value:
        return bool(YES.search(text)) or bool(AFFIRMS.search(text) and not NEGATES.search(text))
    return bool(NEGATES.search(text))


def _result_problems(result: AnswerResult, passing: list[Claim], cited: list[EvidenceItem],
                     empty_result_fails: bool) -> list[str]:
    if not result.items and result.value is None:  # an empty result says nothing that needs backing
        if empty_result_fails and result.kind in ("yes_no", "number"):
            return [f"a {result.kind} result can't be empty"]
        return []
    if not cited:
        return ["no claim that passes the check backs it"]
    problems = [f"the item {item} is in none of the evidence its claims cite" for item in result.items
                if not _item_found(item, cited)]
    value = result.value
    if result.kind == "yes_no":
        if not isinstance(value, bool):
            problems.append("a yes_no result's value must be true or false")
        elif not any(_states(claim.text, value) for claim in passing):
            answer = "yes" if value else "no"
            problems.append(f"no claim that passes the check says {answer} (as {answer!r}, or \"is\" or \"is not\")")
    elif isinstance(value, bool):
        problems.append(f"a {result.kind} result's value can't be true or false")
    elif value is not None:
        claimed = format(Decimal(repr(float(value))).normalize(), "f")
        if not any(_matches(claimed, number) for number in evidence_numbers(cited)):
            problems.append(f"the number {claimed} is in none of the values its claims cite")
    elif result.kind == "number":
        problems.append("a number result needs its value")
    return problems


def _result_label(result: AnswerResult) -> str:
    shown = ", ".join(result.items) if result.items else "" if result.value is None else str(result.value)
    return f'{RESULT_LINE}"{result.kind}: {shown}"'


def check_answer(answer: AnswerDraft, ledger: EvidenceLedger, *, empty_result_fails: bool = True) -> list[str]:
    """`check_claims` on the answer's claims, then a line for the result when the evidence of the claims that pass
    doesn't back it, then the caveats' lines. Each item of the result must be named in that evidence, and a number must
    be one of its numbers. A yes_no result needs a passing claim that reads as that answer. An empty yes_no or number
    result fails, unless `empty_result_fails` is False (a result the check has emptied says nothing)."""
    failures = check_claims(answer.claims, ledger)
    failed = {key.group(0) for line in failures if (key := ANSWER_KEY.match(line))}
    passing = [claim for number, claim in enumerate(answer.claims, 1) if f"claim {number}" not in failed]
    cited = [item for claim in passing for evidence_id in dict.fromkeys(claim.evidence)
             if (item := ledger.get(evidence_id)) is not None]
    problems = _result_problems(answer.result, passing, cited, empty_result_fails)
    if problems:
        failures.append(f"{_result_label(answer.result)}: {'; '.join(problems)}")
    return failures + check_caveats(answer.caveats, ledger)


def check_saved(result: dict[str, Any], ledger: EvidenceLedger) -> list[str]:
    """The check again, on a result about to be saved, against the ledger saved with it: a brief (it has a ranking)
    through `check_citations`, an answer through `check_answer`, where a result the check emptied passes. A result that
    is neither a brief nor an answer fails whole."""
    try:
        if "ranking" in result:
            return check_citations(Brief.model_validate(result), ledger)
        return check_answer(Answer.model_validate(result), ledger, empty_result_fails=False)
    except ValidationError as invalid:
        return [f"the result is neither a brief nor an answer ({invalid.error_count()} fields don't fit)"]


def strip_answer(draft: AnswerDraft, failures: list[str], **meta: str) -> Answer:
    """The draft without the claims and caveats named in `failures`, and with an empty result when its line is there.
    What is removed moves to `removed_claims`."""
    failed = {key.group(0): line for line in failures if (key := ANSWER_KEY.match(line))}
    claims = [claim for number, claim in enumerate(draft.claims, 1) if f"claim {number}" not in failed]
    removed = [failed[f"claim {number}"] for number in range(1, len(draft.claims) + 1) if f"claim {number}" in failed]
    result = draft.result
    result_line = next((line for line in failures if line.startswith(RESULT_LINE)), None)
    if result_line is not None:
        removed.append(result_line)
        result = AnswerResult(kind=result.kind, items=[], value=None)
    caveats, failed_caveats = _kept_caveats(draft.caveats, failures)
    return Answer(question=draft.question, claims=claims, result=result, caveats=caveats,
                  removed_claims=removed + failed_caveats, **meta)


def strip_failing(draft: BriefDraft, failures: list[str], **meta: str) -> Brief:
    """The draft without the reasons, rules and caveats named in `failures`, and without any unit whose header they
    name. What is removed moves to `removed_claims`: one line for a whole unit, and one for each reason, rule or
    caveat."""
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
    caveats, failed_caveats = _kept_caveats(draft.caveats, failures)
    return Brief(question=draft.question, ranking=ranking, caveats=caveats, removed_claims=removed + failed_caveats,
                 **meta)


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
