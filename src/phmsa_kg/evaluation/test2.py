"""Test 2: what the model reads in the 200-narrative pilot, scored, and the hand check that decides whether to read all.

Three things are measured (spec 5.3.1, D34, D40). How often the model's cause category agrees with PHMSA's coded cause
(macro-F1: the coded cause is joined here and nowhere else, so the model never saw it). How many narratives carry a
finding, and a planner signal, with no minimum. And, from the maintainer's hand check of a sample of findings, what
share is correct: at least 90% means read all 8,028 narratives, and anything less means stop. The model's readings come
from the result cache, so scoring costs nothing. The report holds counts and scores, never a quote; the sheet holds
quotes, so git ignores it.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from phmsa_kg import config
from phmsa_kg.evaluation.test5 import Score
from phmsa_kg.extract import narratives
from phmsa_kg.extract.narratives import CheckedReading
from phmsa_kg.facts.models import FINDING_TYPES, FactSet
from phmsa_kg.ids import finding_iri

REPORT_FILE = config.ROOT / "docs" / "evaluation" / "test-2-narratives.md"
SHEET_COLUMNS = ["finding", "incident", "type", "quote", "correct", "note"]
PER_TYPE = 24  # findings of each type on the sheet: about a minute each, inside the 2-hour budget
SHEET_LIMIT = 120
BAR = 0.9  # read all when at least this share of the findings checked are correct (D40)
Z = 1.96  # for a 95% interval
_YES = {"yes", "y", "true", "1", "correct"}
_NO = {"no", "n", "false", "0", "incorrect", "wrong"}


class SheetHasChecks(RuntimeError):
    """The sheet already holds checks, and writing a blank one would erase the maintainer's work."""


class SheetStale(RuntimeError):
    """The sheet holds findings that aren't in the current readings, or that carry another prompt version."""


class DecisionExists(RuntimeError):
    """A decision is already recorded; replacing it needs `--replace`."""


class SheetIncomplete(RuntimeError):
    """Some of the sampled findings aren't checked yet, so no share can be taken."""


class BadCheck(ValueError):
    """A `correct` cell that is neither yes nor no."""


@dataclass
class Stats:
    narratives: int  # narratives read and checked
    with_findings: int
    with_signal: int  # a planner signal: missed_by_inspection, prior_failure_here or contributing_condition
    by_type: dict[str, int]  # findings of each type (those the checks kept)


@dataclass(frozen=True)
class Decision:
    correct: int
    checked: int
    share: float
    low: float  # the 95% Wilson interval of the share
    high: float
    read_all: bool


@dataclass
class Test2Result:
    narratives: int  # the pilot's size
    stats: Stats
    scores: dict[str, Score]
    compared: int  # narratives the model gave a valid cause pair for
    dropped: int  # what the checks dropped
    missing: int  # narratives with no usable reply
    name_candidates: int  # kept quotes the name finder flags, for the privacy pass
    decision: Decision | None  # None until the hand check is filled in
    first_failed: int = 0  # findings the shapes refused in the model's first replies
    reasked: int = 0  # re-asks made about them


# --- the cause reading ---

def f1_per_category(gold: Mapping[str, str], predicted: Mapping[str, str]) -> dict[str, Score]:
    """Precision, recall and F1 for each cause category (the two "other" names are one) and their macro average, over
    the categories that PHMSA coded for at least one narrative. A narrative the model gave no valid reading for is a
    miss for its coded category and a wrong guess for nothing. A score with nothing to divide is 0."""
    truth = {key: narratives.canonical_category(label) for key, label in gold.items()}
    guess = {key: narratives.canonical_category(label) for key, label in predicted.items() if key in truth}
    scores: dict[str, Score] = {}
    for name in sorted(set(truth.values())):
        true = sum(1 for key, label in truth.items() if label == name and guess.get(key) == name)
        guessed = sum(1 for label in guess.values() if label == name)
        support = sum(1 for label in truth.values() if label == name)
        precision = true / guessed if guessed else 0.0
        recall = true / support if support else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        scores[name] = Score(precision, recall, f1, support)
    each = list(scores.values())
    if each:
        scores["macro"] = Score(sum(s.precision for s in each) / len(each), sum(s.recall for s in each) / len(each),
                                sum(s.f1 for s in each) / len(each), sum(s.support for s in each))
    else:
        scores["macro"] = Score(0.0, 0.0, 0.0, 0)
    return scores


def finding_stats(kept: Mapping[str, CheckedReading]) -> Stats:
    by_type: dict[str, int] = {}
    for reading in kept.values():
        for item in reading.findings:
            by_type[item.type] = by_type.get(item.type, 0) + 1
    return Stats(
        narratives=len(kept), with_findings=sum(bool(r.findings) for r in kept.values()),
        with_signal=sum(any(f.type in narratives.PLANNER_SIGNALS for f in r.findings) for r in kept.values()),
        by_type=by_type)


# --- the hand check ---

def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def sheet_rows(kept: Mapping[str, CheckedReading], per_type: int = PER_TYPE, limit: int = SHEET_LIMIT
               ) -> list[dict[str, str]]:
    """Up to `per_type` findings of each type (up to `limit` in all), in the order of the SHA-256 of the finding's IRI,
    so the same readings give the same sheet. A finding's IRI is the one the build gives it (the prompt version, then
    its place in its incident's findings)."""
    pools: dict[str, list[dict[str, str]]] = {kind: [] for kind in FINDING_TYPES}
    for iri, reading in kept.items():
        for n, item in enumerate(reading.findings):
            pools[item.type].append({"finding": finding_iri(iri, narratives.VERSION, n), "incident": iri,
                                     "type": item.type, "quote": item.quote, "correct": "", "note": ""})
    rows = [row for kind in FINDING_TYPES
            for row in sorted(pools[kind], key=lambda row: _hash(row["finding"]))[:per_type]]
    return rows[:limit]


def _filled(path: Path) -> bool:
    with Path(path).open(newline="") as handle:
        return any((row.get("correct") or "").strip() for row in csv.DictReader(handle))


def write_sheet(path: Path, rows: Iterable[dict[str, str]]) -> int:
    """Write the sheet and return its row count. Refuses (SheetHasChecks) when `path` holds any `correct` cell."""
    if Path(path).exists() and _filled(path):
        raise SheetHasChecks(f"{path} already holds checks: it is not overwritten")
    rows = list(rows)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SHEET_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def any_checked(path: Path) -> bool:
    """Whether the maintainer has started the hand check."""
    return Path(path).exists() and _filled(path)


def _current_findings(kept: Mapping[str, CheckedReading]) -> set[str]:
    return {finding_iri(iri, narratives.VERSION, n) for iri, reading in kept.items()
            for n, _ in enumerate(reading.findings)}


def sheet_checksum(path: Path) -> str:
    """The SHA-256 of the sheet file as filled in, recorded in the decision."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_checks(path: Path, kept: Mapping[str, CheckedReading] | None = None) -> list[bool]:
    """Every row's `correct` as a bool. Raises SheetIncomplete when a row is blank (or there are no rows), and BadCheck
    for a cell that is neither yes nor no (the message names the row, never a quote). With `kept` (the current
    readings), raises SheetStale unless every finding IRI on the sheet carries the current prompt version and names a
    finding in those readings."""
    checks: list[bool] = []
    blank = stale = 0
    current = _current_findings(kept) if kept is not None else None
    with Path(path).open(newline="") as handle:
        for number, row in enumerate(csv.DictReader(handle), start=2):
            if current is not None and row.get("finding") not in current:
                stale += 1
                continue
            cell = (row.get("correct") or "").strip().lower()
            if not cell:
                blank += 1
            elif cell in _YES:
                checks.append(True)
            elif cell in _NO:
                checks.append(False)
            else:
                raise BadCheck(f"{path} row {number}: {cell!r} is neither yes nor no")
    if stale:
        raise SheetStale(f"{stale} findings on the sheet aren't findings of the current readings under prompt "
                         f"{narratives.VERSION}: write a new sheet (eval test2 --sheet)")
    if blank or not checks:
        raise SheetIncomplete(f"{blank} of {blank + len(checks)} findings on the sheet aren't checked yet")
    return checks


def wilson(correct: int, checked: int) -> tuple[float, float]:
    """The 95% Wilson score interval for `correct` of `checked`."""
    if not checked:
        return 0.0, 0.0
    p = correct / checked
    denominator = 1 + Z * Z / checked
    center = (p + Z * Z / (2 * checked)) / denominator
    margin = Z * math.sqrt(p * (1 - p) / checked + Z * Z / (4 * checked * checked)) / denominator
    return center - margin, center + margin


def decide(checks: list[bool]) -> Decision:
    """Read all when at least 90% of the findings checked are correct (D40). The share is the point estimate; its
    interval is reported beside it."""
    correct, checked = sum(checks), len(checks)
    low, high = wilson(correct, checked)
    return Decision(correct, checked, correct / checked if checked else 0.0, low, high,
                    read_all=bool(checked) and correct * 10 >= checked * 9)


def write_decision(path: Path, decision: Decision, *, run: str, batch_run: str, sheet_sha256: str,
                   replace: bool = False) -> bool:
    """`data/narrative-decision.json`: the decision the build reads (D40), with the evidence, the prompt version, the
    checksum of the filled sheet it came from, the extraction's batch run, and the run that decided. An existing
    decision is not overwritten unless `replace` (DecisionExists); one for the same sheet, prompt and batch run is
    left as it is. Returns whether the file was written."""
    path = Path(path)
    if path.exists() and not replace:
        try:
            old = json.loads(path.read_text())
        except json.JSONDecodeError:
            old = {}
        if (old.get("sheet_sha256"), old.get("prompt_version"), old.get("batch_run")) == (
                sheet_sha256, narratives.VERSION, batch_run):
            return False
        raise DecisionExists(f"{path} already holds a decision: run with --replace to overwrite it")
    record = {"decision": "read all" if decision.read_all else "stop", "correct": decision.correct,
              "checked": decision.checked, "share": round(decision.share, 4),
              "interval": [round(decision.low, 4), round(decision.high, 4)], "bar": BAR,
              "model": narratives.MODEL, "prompt_version": narratives.VERSION, "run": run, "batch_run": batch_run,
              "sheet_sha256": sheet_sha256, "decided_at": datetime.now(UTC).isoformat(timespec="seconds")}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2) + "\n")
    return True


# --- the inputs and the report ---

def latest_facts(build_dir: Path | None = None) -> FactSet:
    """The facts of the latest build (the pilot sample and the coded causes come from it)."""
    root = Path(build_dir or config.BUILD_DIR)
    return FactSet.model_validate_json((root / (root / "latest.txt").read_text().strip() / "facts.json").read_text())


def coded_categories(iris: Iterable[str]) -> dict[str, str]:
    """PHMSA's coded cause category of each incident, from the latest build. The only place code joins it to the
    model's reading."""
    facts = latest_facts()
    by_iri = {c.iri: c for c in facts.causes}
    wanted = set(iris)
    found: dict[str, str] = {}
    for incident in facts.incidents:
        if incident.iri in wanted:
            cause = by_iri[incident.cause_iri]
            found[incident.iri] = by_iri[cause.broader_iri].label if cause.broader_iri else cause.label
    return found


def run(extraction: narratives.Extraction, coded: Mapping[str, str], pilot: int, decision: Decision | None = None
        ) -> Test2Result:
    """Score the model's readings (`extraction`, from the cache) against the coded causes of the pilot's narratives."""
    predicted = {iri: label for iri, label in extraction.first_cause.items() if label}  # as the model first answered
    gold = {iri: label for iri, label in coded.items()}
    return Test2Result(
        narratives=pilot, stats=finding_stats(extraction.kept), scores=f1_per_category(gold, predicted),
        compared=len(predicted), dropped=sum(len(found) for found in extraction.dropped.values()),
        missing=len(extraction.missing), name_candidates=extraction.name_candidates, decision=decision,
        first_failed=extraction.first_failed, reasked=extraction.reasked)


def _share(part: int, whole: int) -> str:
    return f"{part} of {whole} ({100 * part / whole:.0f}%)" if whole else f"{part} of 0"


def render(result: Test2Result) -> str:
    """The report: counts and scores only."""
    stats = result.stats
    lines = ["# Test 2: reading the narratives", "",
             (f"Model `{narratives.MODEL}`, prompt `{narratives.VERSION}`. This report is generated by `phmsa-kg eval "
              "test2`: every number comes from the model's cached readings of the pilot's narratives and PHMSA's coded "
              "causes, which the model never saw. It holds counts and scores, never a quote."), "",
             "## What the test measures", "",
             ("Does the model's reading of a narrative agree with PHMSA's coded cause, and do its findings hold up? "
              "Findings reach the graph only when at least 90% of those the maintainer checks by hand are correct "
              "(D40)."), "",
             "## What was read", "",
             f"- Narratives in the pilot: {result.narratives}",
             f"- Read, and kept by the checks: {stats.narratives}",
             f"- Without a usable reply: {result.missing}",
             (f"- Dropped by the checks (a cause pair that isn't PHMSA's, a type, a quote not in the text, a repeat, or "
              f"the shapes): {result.dropped}"),
             (f"- Findings the shapes refused in the model's first replies: {result.first_failed} first-pass failures, "
              f"{result.reasked} re-asks. The cause scored below is the first reply's, before any re-ask; the "
              "findings counted and checked are the ones kept after the re-asks."),
             f"- Kept quotes the name finder flags, for the privacy pass: {result.name_candidates}", "",
             "## Findings", "",
             f"- Narratives with at least one finding: {_share(stats.with_findings, stats.narratives)}",
             (f"- Narratives with a planner signal (`missed_by_inspection`, `prior_failure_here` or "
              f"`contributing_condition`): {_share(stats.with_signal, stats.narratives)}"), "",
             "| Type | Findings |", "|---|---|"]
    lines += [f"| {kind} | {stats.by_type.get(kind, 0)} |" for kind in FINDING_TYPES]
    lines += ["", "## The cause category against PHMSA's code", ""]
    if not result.compared:
        lines += ["No readings yet, so nothing is scored.", ""]
    else:
        lines += [(f"The model gave a valid cause for {result.compared} narratives. A narrative without one counts as a "
                   "miss for its coded category. The two files' names for \"other\" are one category."), "",
                  "| Category | Precision | Recall | F1 | Coded |", "|---|---|---|---|---|"]
        lines += [f"| {name} | {s.precision:.2f} | {s.recall:.2f} | {s.f1:.2f} | {s.support} |"
                  for name, s in result.scores.items()]
        lines += [""]
    lines += ["## The hand check and the decision", ""]
    if result.decision is None:
        lines += [("No hand check yet: the findings sheet is blank, so there is no decision, and no finding reaches the "
                   "graph. After the maintainer fills the sheet, run `phmsa-kg eval test2` again."), ""]
    else:
        d = result.decision
        lines += [(f"{d.correct} of {d.checked} findings checked are correct: {100 * d.share:.1f}% "
                   f"(95% interval {100 * d.low:.1f}% to {100 * d.high:.1f}%). The bar is {100 * BAR:.0f}%."), "",
                  (f"The gate uses the point estimate of the checked share (at least {100 * BAR:.0f}%); the Wilson "
                   f"interval is reported beside it, not used. The share is type-balanced: up to {PER_TYPE} checked per "
                   "type, so a rare type counts as much as a common one."), "",
                  f"**Decision: {'read all' if d.read_all else 'stop'}.** " +
                  ("The findings of all the narratives are read into the graph." if d.read_all else
                   "No finding reaches the graph; CQ7 is answered by searching the narratives and reading the one "
                   "a question is about."), ""]
    return "\n".join(lines)


def write_report(path: Path, result: Test2Result) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(render(result))
