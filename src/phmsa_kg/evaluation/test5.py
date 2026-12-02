"""Test 5: what the model reads from the final orders, scored against the maintainer's hand labels.

The sheet (`benchmark/final-orders/labels.csv`) has a row for each alleged violation of the sampled cases: the case,
the violation's IRI, the citation as written, and empty `outcome` and `where` columns for the maintainer to fill in
(upheld, withdrawn or not decided; the page or paragraph). It holds nothing from an order's text. The model's readings
come from the result cache, so scoring costs nothing, and they are scored here only: the graph's outcomes come from
the hand labels (Decision 4). The report holds counts and scores, never a quote.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from phmsa_kg import config
from phmsa_kg.extract import labels as hand_labels
from phmsa_kg.extract.labels import LABEL_COLUMNS, OUTCOMES
from phmsa_kg.extract.orders import MODEL, PURPOSE, VERSION

REPORT_FILE = config.ROOT / "docs" / "evaluation" / "test-5-final-orders.md"


class SheetHasLabels(RuntimeError):
    """The sheet already holds labels, and writing a blank one would erase the maintainer's work."""


@dataclass(frozen=True)
class Score:
    precision: float
    recall: float
    f1: float
    support: int  # how many labeled violations are this outcome


@dataclass(frozen=True)
class PromptScore:
    scores: dict[str, Score]
    correct: int  # labeled violations read as labeled
    false_withdrawn: int  # labeled violations read as withdrawn that the label says are not


TRIED_NOTE = ("The other prompts were written after reading the current prompt's errors against these same hand labels, "
              "to stop the model reading a withdrawn or reduced penalty, or a withdrawn compliance order, as a "
              "withdrawn violation. Because they were tuned on the labels they are scored on, their scores here are "
              "optimistic, and a prompt is adopted only if it scores better even so. A fair measure of a change needs "
              "orders the prompt was not tuned on.")


def prompt_score(labeled: dict[str, str], predicted: dict[str, str]) -> PromptScore:
    return PromptScore(f1_per_outcome(labeled, predicted),
                       sum(1 for key, label in labeled.items() if predicted.get(key) == label),
                       sum(1 for key, label in labeled.items()
                           if predicted.get(key) == "withdrawn" and label != "withdrawn"))


@dataclass
class Test5Result:
    total: int  # alleged violations in the sampled cases
    labeled: int
    predicted: int  # alleged violations the model gave a checked outcome for
    scores: dict[str, Score]
    dropped: int = 0  # model outcomes dropped by the checks
    quote_checked: int = 0  # model outcomes for a listed violation, whose quotes were looked for
    missing: int = 0  # cases the model gave no usable reply for
    name_candidates: int = 0  # kept quotes the name finder flags
    tried: dict[str, PromptScore] = field(default_factory=dict)  # prompts tried and not adopted, by version
    current: PromptScore | None = None  # the current prompt's row of the same comparison


def sheet_rows(cases: Iterable[Any]) -> list[dict[str, str]]:
    """One row for each alleged violation of the cases, by case, in the order the case lists them."""
    return [{"case": case.iri, "violation": violation.iri, "citation": violation.citation, "outcome": "", "where": ""}
            for case in sorted(cases, key=lambda case: case.iri) for violation in case.violations]


def write_sheet(path: Path, cases: Iterable[Any]) -> int:
    """Write the blank sheet and return its row count. Refuses (SheetHasLabels) when `path` holds any outcome or
    where cell."""
    if Path(path).exists() and (hand_labels.read_labels(path) or hand_labels.wheres(path)):
        raise SheetHasLabels(f"{path} already holds labels: it is not overwritten")
    rows = sheet_rows(cases)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=LABEL_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def f1_per_outcome(gold: dict[str, str], predicted: dict[str, str]) -> dict[str, Score]:
    """Precision, recall and F1 for each outcome, and their macro average. A labeled violation the model gave no
    outcome for is a miss for its label and a wrong guess for nothing. A score with nothing to divide is 0. The macro
    average is over the outcomes with a labeled violation only."""
    scores: dict[str, Score] = {}
    for name in OUTCOMES:
        true = sum(1 for key, label in gold.items() if label == name and predicted.get(key) == name)
        guessed = sum(1 for key, label in predicted.items() if key in gold and label == name)
        support = sum(1 for label in gold.values() if label == name)
        precision = true / guessed if guessed else 0.0
        recall = true / support if support else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        scores[name] = Score(precision, recall, f1, support)
    each = [score for score in scores.values() if score.support] or list(scores.values())
    scores["macro"] = Score(sum(score.precision for score in each) / len(each),
                            sum(score.recall for score in each) / len(each), sum(score.f1 for score in each) / len(each),
                            sum(score.support for score in each))
    return scores


def run(labeled: dict[str, str], predicted: dict[str, str], *, cases: Iterable[Any], dropped: int,
        quote_checked: int, missing: int = 0, name_candidates: int = 0,
        tried: dict[str, dict[str, str]] | None = None) -> Test5Result:
    """Score the model's `predicted` outcomes (by violation IRI) against the hand `labeled` ones, and the outcomes of
    prompts `tried` and not adopted (by version) the same way, for comparison. A tried prompt with no readings is left
    out."""
    scored = {version: prompt_score(labeled, guesses) for version, guesses in (tried or {}).items() if guesses}
    return Test5Result(total=sum(len(case.violations) for case in cases), labeled=len(labeled),
                       predicted=len(predicted), scores=f1_per_outcome(labeled, predicted), dropped=dropped,
                       quote_checked=quote_checked, missing=missing, name_candidates=name_candidates, tried=scored,
                       current=prompt_score(labeled, predicted) if scored else None)


def _percent(value: float) -> str:
    return f"{value:.2f}"


def render(result: Test5Result) -> str:
    """The report: counts and scores only."""
    lines = ["# Test 5: final-order outcomes", "",
             (f"Model `{MODEL}`, prompt `{VERSION}`, purpose `{PURPOSE}`. This report is generated by `phmsa-kg eval "
              "test5`: every number comes from the maintainer's hand labels (`benchmark/final-orders/labels.csv`) and "
              "the model's cached readings of the sampled orders. It holds counts and scores, never a quote."), "",
             "## What the test measures", "",
             ("Can a model read what a final order decided for each alleged violation? For each alleged violation of "
              "the sampled cases the maintainer labels what the order decided (`upheld`, `withdrawn` or `not "
              "decided`); the model's reading is scored against it. The model's readings are scored here only: the "
              "graph's outcomes come from the hand labels (Decision 4)."), "",
             "## What was read", "",
             f"- Alleged violations in the sampled cases: {result.total}",
             f"- Hand-labeled: {result.labeled}",
             f"- Read by the model, and kept by the checks: {result.predicted}",
             f"- Dropped by the checks (an unlisted violation, a repeat, or a quote not in the text): {result.dropped}",
             f"- Quotes checked: {result.quote_checked}",
             f"- Orders with no usable reply: {result.missing}",
             f"- Kept quotes the name finder flags, for the privacy pass: {result.name_candidates}", ""]
    if not result.labeled:
        lines += ["## Scores", "", ("No labels yet: the sheet is blank, so nothing is scored. Once the maintainer has "
                                    "labeled it, run `phmsa-kg eval test5` again."), ""]
        return "\n".join(lines)
    lines += ["## Scores", "", "| Outcome | Precision | Recall | F1 | Labeled |", "|---|---|---|---|---|"]
    lines += [f"| {name} | {_percent(score.precision)} | {_percent(score.recall)} | {_percent(score.f1)} | "
              f"{score.support} |" for name, score in result.scores.items()]
    lines += ["", ("A labeled violation the model gave no checked outcome for counts as a miss for its label. The macro "
                   "average over the outcomes with a labeled violation leaves out any outcome with none."), ""]
    if result.tried and result.current is not None:
        lines += ["## Other prompts tried", "",
                  "| Prompt | Macro F1 | " + " | ".join(f"{name} F1" for name in OUTCOMES)
                  + " | Read as labeled | Wrongly read as withdrawn |", "|---|---|" + "---|" * (len(OUTCOMES) + 2)]
        for version, row in {VERSION: result.current, **result.tried}.items():
            name = f"`{version}` (current)" if version == VERSION else f"`{version}`"
            lines.append(f"| {name} | {_percent(row.scores['macro'].f1)} | "
                         + " | ".join(_percent(row.scores[outcome].f1) for outcome in OUTCOMES)
                         + f" | {row.correct} of {result.labeled} | {row.false_withdrawn} |")
        lines += ["", TRIED_NOTE, ""]
    return "\n".join(lines)


def write_report(path: Path, result: Test5Result) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(render(result))
