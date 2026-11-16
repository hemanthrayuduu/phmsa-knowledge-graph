"""Test 6's scoring (Decision 3): every setup returns a structured `AnswerResult`, and code compares it with the gold
answer. No model judges and no one grades by hand, so the comparison carries no judge's noise and costs nothing.

A score is a number from 0 to 1. A gold answer is `{"kind", "items", "value"}`, and the rule depends on its kind:

Items (of a list or a ranking, the answer's and the gold's) are normalised before they are compared: trimmed, case
ignored, a leading `§`, `Section` or `Sec.` and `49 CFR` / `49 C.F.R.` dropped, runs of spaces and punctuation other
than a dot collapsed to one space, and an IRI reduced to its identifying tail (an operator IRI to its ID, a section IRI
to its number, a cause IRI to its label). So `§ 195.452`, `49 CFR 195.452`, `Section 195.452` and the section's IRI are
one item.

- `list`: F1 over the sets of items. A repeated item counts once.
  Precision is the share of the answer's items that are gold, recall the share of gold items the answer has. Two empty
  lists score 1, and an empty list against a gold list with items scores 0.
- `ranking`: overlap of the top k, where k is the number of gold items. Only the answer's first k distinct items count,
  and the score is how many of them are among the gold items, divided by k. The order inside the top k is not scored.
  An answer with fewer than k items loses the missing ones.
- `number`: 1 when the value matches, else 0. A gold value that is a whole number (a count) must be matched exactly;
  any other gold value (a rate) is matched within 1% of the gold value, or, when the question states its precision
  (`places` in the gold), within half a unit of the last stated place if that is wider. A gold of 0 must be matched
  exactly. An answer
  with no value scores 0.
- `yes_no`: 1 when the answer's value is exactly the gold's boolean, else 0. An answer with no value scores 0.

What a gold answer lists under `evidence` (the narrative chunks behind a CQ7 cause) is not scored: the chunk's IRI can
be built from the question, so only the coded cause counts, and the claim check requires the cited evidence.

An answer of another kind than the gold's scores 0, and so does a refusal to answer (no items and no value).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from phmsa_kg import config

REL_TOLERANCE = 0.01  # a rate matches within 1% of the gold value


_PREFIX = re.compile(r"^(?:(?:49\s*c\.?\s*f\.?\s*r\.?|§+|sections?\b\.?|sec\b\.?)\s*)+")
_NOT_KEY = re.compile(r"[^a-z0-9.]+")


def _iri_tail(item: str) -> str:
    """An IRI of the project's to what identifies it: an operator's ID, a section's number, a cause's label key."""
    rest = item[len(config.ID):]
    kind, _, tail = rest.partition("/")
    if kind == "operator":
        return tail
    if kind == "cfr" and tail.startswith("49/") and tail.count("/") == 1:
        return tail[3:]
    if kind == "cause":
        return tail.rsplit("/", 1)[-1]
    return item


def normalize(item: object) -> str:
    text = str(item).strip()
    if text.startswith(config.ID):
        text = _iri_tail(text)
    text = text.casefold()
    text = _PREFIX.sub("", text)
    return _NOT_KEY.sub(" ", text).strip() if not text.startswith("http") else text


def _parts(result: Any) -> tuple[str, list[str], Any]:
    data = result if isinstance(result, Mapping) else result.model_dump()
    return data["kind"], [normalize(i) for i in data.get("items") or []], data.get("value")


def _f1(answer: list[str], gold: list[str]) -> float:
    given, wanted = set(answer), set(gold)
    if not given and not wanted:
        return 1.0
    hits = len(given & wanted)
    if not hits:
        return 0.0
    precision, recall = hits / len(given), hits / len(wanted)
    return 2 * precision * recall / (precision + recall)


def _top_overlap(answer: list[str], gold: list[str]) -> float:
    wanted = list(dict.fromkeys(gold))
    if not wanted:
        return 1.0 if not answer else 0.0
    first = list(dict.fromkeys(answer))[:len(wanted)]
    return len(set(first) & set(wanted)) / len(wanted)


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: Any, gold: Any, places: int | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 0.0
    if _is_count(gold) or gold == 0:
        return float(value == gold)
    allowed = REL_TOLERANCE * abs(gold)
    if places is not None:
        allowed = max(allowed, 0.5 * 10 ** -places)
    return float(abs(value - gold) <= allowed + 1e-12)


def score(result: Any, gold: Mapping[str, Any]) -> float:
    """The score of `result` (an `AnswerResult` or its dict) against `gold`, by the rules above."""
    kind, items, value = _parts(result)
    if kind != gold["kind"]:
        return 0.0
    gold_items = [normalize(i) for i in gold.get("items") or []]
    if kind == "list":
        return _f1(items, gold_items)
    if kind == "ranking":
        return _top_overlap(items, gold_items)
    if kind == "number":
        return _number(value, gold["value"], gold.get("places"))
    if kind == "yes_no":
        return float(isinstance(value, bool) and value == gold["value"])
    raise ValueError(f"unknown kind {kind!r}")
