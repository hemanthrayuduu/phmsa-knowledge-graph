"""Test 3: name resolution (spec 6.1, Decisions 5 and 6 of plan 3).

Operators are joined by PHMSA's operator ID, so a score against those same IDs would be trivial. Instead every name
PHMSA's files write for an operator (its name and its aliases) goes through the lookup agents use, `find_operator`, and
is scored against the true operator ID. Precision: of the lookups that gave an answer, the share whose ID is right.
Recall: of all the names, the share that returned the right ID. A lookup that finds several operators refuses to pick
one: that is no answer, not a wrong one, and it is reported apart (with how often the truth was among its candidates),
as are the names that find nothing.

Manufacturers: `data/lookups/manufacturers.draft.csv` is the draft table frozen before the review, and
`manufacturers.csv` is the reviewed table. Precision is the share of the draft's names that the review kept; recall
is the share of spellings that name a manufacturer, by the review, that the draft mapped to a name. For Release 1.0
the review was drafted by Claude for the spellings the maintainer hadn't yet reviewed, then checked and corrected by
the maintainer (`REVIEW_MADE`); it scores the draft, a rule-based normaliser, not Claude. The report holds counts and
scores only.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from phmsa_kg import config
from phmsa_kg.facts.models import Operator
from phmsa_kg.ingest.manufacturers import read_lookup as read_table

REPORT_FILE = config.ROOT / "docs" / "evaluation" / "test-3-names.md"
DRAFT_FILE = config.ROOT / "data" / "lookups" / "manufacturers.draft.csv"
REVIEWED_FILE = config.ROOT / "data" / "lookups" / "manufacturers.csv"
Lookup = Callable[[str], Mapping[str, Any]]  # a name -> the values of `find_operator`'s evidence item

__all__ = ["read_table"]


# How the reviewed manufacturer table of Release 1.0 was made, said wherever its scores are shown.
REVIEW_MADE = ("How the reviewed table was made: the maintainer reviewed 47 of the 339 spellings by hand; Claude drafted "
               "names for the other 292 (written rules, with a confidence and a reason for each), and the maintainer "
               "checked them, changed one and had three groups merged (ten spellings). It is a Claude-drafted, "
               "maintainer-checked reference, not one written by hand from scratch. It scores the draft, a rule-based "
               "normaliser, not Claude.")

@dataclass(frozen=True)
class OperatorScores:
    names: int
    answered: int  # lookups that returned exactly one operator
    correct: int
    ambiguous: int  # several operators: the lookup refused to pick
    ambiguous_holds_truth: int  # of those, the ones whose candidates include the right ID
    not_found: int

    @property
    def precision(self) -> float:
        return self.correct / self.answered if self.answered else 0.0

    @property
    def recall(self) -> float:
        return self.correct / self.names if self.names else 0.0


def names_of(operators: list[Operator]) -> dict[str, set[int]]:
    """Every name and alias the files write for an operator, each with the IDs that filed under that exact spelling."""
    found: dict[str, set[int]] = {}
    for operator in operators:
        for name in [operator.name, *operator.aliases]:
            if name and name.strip():
                found.setdefault(name, set()).add(operator.operator_id)
    return found


def operator_scores(names: Mapping[str, set[int]], lookup: Lookup) -> OperatorScores:
    """Run each name through `lookup` and score it against the IDs that filed under that spelling."""
    answered = correct = ambiguous = holds = missing = 0
    for name, truth in names.items():
        values = lookup(name)
        candidates = [candidate["operator_id"] for candidate in values.get("candidates", [])]
        if not candidates:
            missing += 1
        elif len(candidates) > 1 or values.get("ambiguous"):
            ambiguous += 1
            holds += bool(truth & set(candidates))
        else:
            answered += 1
            correct += candidates[0] in truth
    return OperatorScores(len(names), answered, correct, ambiguous, holds, missing)


_SUFFIXES = ["LLC", "L.L.C.", "L.L.C", "Inc", "Inc.", "Incorporated", "Co", "Co.", "Company", "Corp", "Corp.",
             "Corporation", "LP", "L.P.", "L.P", "Ltd"]
_SUFFIX = re.compile(r"[\s,]+(?:" + "|".join(re.escape(s) for s in sorted(_SUFFIXES, key=len, reverse=True))
                     + r")\s*$", re.IGNORECASE)


def _no_punctuation(name: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", "", name).split())


def _no_suffix(name: str) -> str:
    return _SUFFIX.sub("", name).rstrip(" ,")


def _swap_ampersand(name: str) -> str:
    if "&" in name:
        return " ".join(name.replace("&", " and ").split())
    return re.sub(r"\s+and\s+", " & ", name, flags=re.IGNORECASE)


_RULES: dict[str, Callable[[str], str]] = {
    "lower case": str.lower, "punctuation removed": _no_punctuation, "legal suffix dropped": _no_suffix,
    "ampersand swapped": _swap_ampersand}


def name_variants(names: Mapping[str, set[int]]) -> dict[str, dict[str, set[int]]]:
    """For each rule, the variants it makes of the indexed spellings, each with the IDs of every spelling that made it.
    A variant equal to its source is skipped."""
    found: dict[str, dict[str, set[int]]] = {rule: {} for rule in _RULES}
    for rule, change in _RULES.items():
        for name, truth in names.items():
            variant = change(name)
            if variant.strip() and variant != name:
                found[rule].setdefault(variant, set()).update(truth)
    return found


@dataclass(frozen=True)
class ManufacturerScores:
    draft_names: int  # distinct names the draft gives
    kept_names: int  # of those, the ones the review also gives
    named: int  # spellings the review says name a manufacturer
    mapped: int  # of those, the ones the draft gave a name
    same_name: int  # of the mapped, the ones the review kept under the same name

    @property
    def precision(self) -> float:
        return self.kept_names / self.draft_names if self.draft_names else 0.0

    @property
    def recall(self) -> float:
        return self.mapped / self.named if self.named else 0.0


def manufacturer_scores(draft: Mapping[str, str], reviewed: Mapping[str, str]) -> ManufacturerScores:
    draft_names = {name for name in draft.values() if name}
    kept = draft_names & {name for name in reviewed.values() if name}
    named = [spelling for spelling, name in reviewed.items() if name]
    mapped = [spelling for spelling in named if draft.get(spelling)]
    return ManufacturerScores(len(draft_names), len(kept), len(named), len(mapped),
                              sum(draft[spelling] == reviewed[spelling] for spelling in mapped))


def _percent(value: float) -> str:
    return f"{100 * value:.1f}%"


def render(operators: OperatorScores, manufacturers: ManufacturerScores | None, *, build: str | None = None,
           variants: Mapping[str, OperatorScores] | None = None) -> str:
    lines = ["# Test 3: name resolution", "",
             ("Generated by `phmsa-kg eval test3`. Counts and scores only: no name is printed here."), ""]
    if build:
        lines += [f"Operators were looked up in build `{build}`.", ""]
    lines += ["## Operators, indexed spellings (ceiling)", "",
              ("Every name PHMSA's files write for an operator (its name and its aliases, each spelling once) goes "
               "through `find_operator`, the lookup agents use, and is scored against the operator ID the spelling "
               "was filed under. These are the exact spellings the graph indexes, so a high precision here is close "
               "to guaranteed: this is a ceiling, plus a count of name collisions (the ambiguous lookups), and not a "
               "test of how people write a name. See the variants below for that. A lookup that finds several "
               "operators refuses to pick one: that is no answer, not a wrong one."), "",
              f"- Names looked up: {operators.names}",
              f"- Answered (exactly one operator found): {operators.answered}, of which right: {operators.correct}",
              (f"- Ambiguous (several found, none picked): {operators.ambiguous}; the right operator was among the "
               f"candidates for {operators.ambiguous_holds_truth}"),
              f"- Not found: {operators.not_found}",
              f"- Precision (right of answered): {_percent(operators.precision)}",
              f"- Recall (right of all names): {_percent(operators.recall)}",
              ("- `find_operator` also returns operators whose name or alias merely contains all the words of the name, so "
               "a short name that is inside other operators' names comes back with several candidates: ambiguous, "
               "never a wrong answer."), "",
              ]
    if variants:
        lines += ["## Variants generated by code", "",
                  ("Each indexed spelling is rewritten by a rule (lower case; punctuation removed; a trailing legal "
                   "suffix dropped: LLC, Inc, Co, Corp, LP, Ltd and their punctuated forms; `&` written as `and` and "
                   "the reverse), a variant equal to its source is skipped, and each variant is scored the same way. "
                   "This is a fairer, still partial, measure of lookups that don't match the index letter for letter. "
                   "Variants is the count of distinct rewritten names the rule produced."), "",
                  "| Rule | Variants | Answered | Right | Ambiguous | Not found | Precision | Recall |",
                  "|---|---|---|---|---|---|---|---|"]
        lines += [f"| {rule} | {s.names} | {s.answered} | {s.correct} | {s.ambiguous} | {s.not_found} | "
                  f"{_percent(s.precision)} | {_percent(s.recall)} |" for rule, s in variants.items()]
        lines += [""]
    lines += ["## Manufacturers, the draft against the reviewed table", ""]
    if manufacturers is None:
        lines += [("Pending the review of `data/lookups/manufacturers.csv` (about an hour, spec 6.4). The "
                   "draft is frozen as `data/lookups/manufacturers.draft.csv`; once the review is done, run "
                   "`phmsa-kg eval test3` again and this section holds the scores."), ""]
    else:
        lines += [("The draft table (`manufacturers.draft.csv`, frozen before the review) against the reviewed "
                   "`manufacturers.csv`. Precision is the share of the draft's names the review kept; recall is the "
                   "share of spellings that name a manufacturer, by the review, that the draft mapped."), "",
                  REVIEW_MADE, "",
                  f"- Names in the draft: {manufacturers.draft_names}, kept by the review: {manufacturers.kept_names}",
                  (f"- Spellings that name a manufacturer, by the review: {manufacturers.named}; mapped by the draft: "
                   f"{manufacturers.mapped}, under the same name: {manufacturers.same_name}"),
                  f"- Precision: {_percent(manufacturers.precision)}",
                  f"- Recall: {_percent(manufacturers.recall)}", ""]
    return "\n".join(lines)


def write_report(path: Path, text: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text)
