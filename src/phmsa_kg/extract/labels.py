"""The maintainer's hand labels for the sampled final orders, and the orders' manifest (Decision 4).

The graph's order outcomes come from these labels only. The model's readings are scored in test 5 and never enter
the graph. `labels.csv` holds case IDs, violation IRIs, citations as written and the labels, and nothing from the
text of an order. A build reads it without any API, and until it holds labels no outcome reaches the graph."""

from __future__ import annotations

import csv
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

from phmsa_kg import config
from phmsa_kg.facts.models import FinalOrder, OrderOutcome
from phmsa_kg.ids import case_iri, final_order_iri

LABEL_COLUMNS = ["case", "violation", "citation", "outcome", "where"]
OUTCOMES = ("upheld", "withdrawn", "not decided")
DECIDED = ("upheld", "withdrawn")  # the outcomes the graph records: a decided alleged violation


class BadLabel(ValueError):
    """A label that is none of upheld, withdrawn, not decided, or blank."""


def read_manifest(directory: Path = config.FINAL_ORDERS_DIR) -> list[dict[str, str]]:
    """The sample's manifest rows (cpf, doc_type, date, url, sha256_pdf, words); none when there is no manifest."""
    return _rows(Path(directory) / "manifest.csv")


def _rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def final_orders_for(manifest: Path, cases: Iterable[Any]) -> list[FinalOrder]:
    """A FinalOrder for each manifest row whose case is among `cases` (objects with `iri` and `cpf`)."""
    known = {case.cpf: case.iri for case in cases}
    found = []
    for row in _rows(Path(manifest)):
        if row["cpf"] in known:
            found.append(FinalOrder(iri=final_order_iri(row["cpf"]), case_iri=known[row["cpf"]], cpf=row["cpf"],
                                    doc_type=row["doc_type"], date=date.fromisoformat(row["date"]), url=row["url"],
                                    words=int(row["words"])))
    return found


def sample_cases(raw_dir: Path = config.RAW_DIR) -> list[Any]:
    """The enforcement cases of the sampled orders, with their alleged violations, from the snapshot's enforcement
    file. A sampled case the file doesn't hold is left out."""
    from phmsa_kg.ingest.enforcement import read_cases

    sampled = {row["cpf"] for row in read_manifest(Path(raw_dir) / config.FINAL_ORDERS_DIR.relative_to(config.RAW_DIR))}
    cases, _ = read_cases(Path(raw_dir) / config.ENFORCEMENT_FILE.relative_to(config.RAW_DIR), None, set(), [])
    return [case for case in cases if case.cpf in sampled]


def read_texts(directory: Path = config.FINAL_ORDERS_DIR) -> dict[str, str]:
    """Each sampled order's text by case number (CPF). The texts are scrubbed: names are `[NAME]`."""
    return {row["cpf"]: (Path(directory) / f"{row['cpf']}.txt").read_text() for row in read_manifest(directory)
            if (Path(directory) / f"{row['cpf']}.txt").exists()}


def read_labels(path: Path = config.ORDER_LABELS_FILE) -> dict[str, str]:
    """The labeled violations as `{violation IRI: outcome}`, blank labels left out. Raises BadLabel for any other
    value (the message names the label's row, never anything from an order)."""
    labels: dict[str, str] = {}
    if not Path(path).exists():
        return labels
    with Path(path).open(newline="") as handle:
        for number, row in enumerate(csv.DictReader(handle), start=2):
            label = (row.get("outcome") or "").strip().lower()
            if label and label not in OUTCOMES:
                raise BadLabel(f"{path} row {number}: the label {label!r} is none of {', '.join(OUTCOMES)}")
            if label:
                labels[row["violation"]] = label
    return labels


def wheres(path: Path) -> dict[str, str]:
    with Path(path).open(newline="") as handle:
        return {row["violation"]: row["where"].strip() for row in csv.DictReader(handle) if row.get("where", "").strip()}


def _cases(path: Path) -> dict[str, str]:
    """The case IRI of each violation on the sheet."""
    with Path(path).open(newline="") as handle:
        return {row["violation"]: row["case"] for row in csv.DictReader(handle)}


def outcomes_from_labels(path: Path, cases: Iterable[Any], orders: Iterable[FinalOrder], problems: list[str], *,
                         sample: Iterable[str] | None = None, counts: dict[str, int] | None = None) -> list[OrderOutcome]:
    """An outcome for each decided label (upheld or withdrawn) whose violation belongs to a case with a final order
    here. `not decided` and blank labels add nothing. A label for a case with no order is listed in `problems`, and so
    is one for a violation absent from the whole sample (`sample`: every manifest case number; `cases` may be a slice of
    it). A label for a sampled case outside `cases` is only counted, in `counts["out_of_slice"]`. Nothing is read when
    the sheet is absent."""
    if not Path(path).exists():
        return []
    labeled = read_labels(path)
    placed = wheres(path)
    order_of = {order.case_iri: order.iri for order in orders}
    found: list[OrderOutcome] = []
    seen: set[str] = set()
    for case in cases:
        for violation in case.violations:
            label = labeled.get(violation.iri)
            if label is None:
                continue
            seen.add(violation.iri)
            if label in DECIDED and case.iri in order_of:
                found.append(OrderOutcome(violation_iri=violation.iri, order_iri=order_of[case.iri],
                                          outcome=label, where=placed.get(violation.iri) or None))  # type: ignore[arg-type]
            elif label in DECIDED:
                problems.append(f"order label for a violation of case {case.iri.rsplit('/', 1)[1]}: the case has no "
                                "final order in the sample")
    outside = sorted(set(labeled) - seen)
    in_sample = {case_iri(cpf) for cpf in sample or ()}
    sheet_case = _cases(path)
    elsewhere = [iri for iri in outside if sheet_case.get(iri) in in_sample]
    if counts is not None:
        counts["out_of_slice"] = len(elsewhere)
    problems += [f"order label for a violation no case here holds: {iri}" for iri in outside if iri not in elsewhere]
    return found
