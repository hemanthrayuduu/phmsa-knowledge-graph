"""Test 5: the model's readings of final orders scored against the maintainer's hand labels, and the blank sheet. Every
text and label here is invented."""

import csv
from types import SimpleNamespace

import pytest

from phmsa_kg.evaluation import test5
from phmsa_kg.extract import labels
from phmsa_kg.facts.models import AllegedViolation
from phmsa_kg.ids import case_iri, violation_iri


def violation(cpf, citation):
    return AllegedViolation(iri=violation_iri(cpf, citation), case_iri=case_iri(cpf), citation=citation,
                            section_number=None, paragraph=None, category_iri=None)


def cases():
    return [SimpleNamespace(iri=case_iri("B-2"), cpf="B-2", violations=[violation("B-2", "195.402(c)")]),
            SimpleNamespace(iri=case_iri("A-1"), cpf="A-1", violations=[violation("A-1", "195.452(h)"),
                                                                        violation("A-1", "49 U.S.C. 60118")]),
            SimpleNamespace(iri=case_iri("C-3"), cpf="C-3", violations=[violation("C-3", "195.1")])]


def test_f1_per_outcome():
    gold = {"a": "upheld", "b": "upheld", "c": "withdrawn", "d": "not decided", "e": "upheld"}
    predicted = {"a": "upheld", "b": "withdrawn", "c": "withdrawn", "d": "upheld"}  # nothing for e
    scores = test5.f1_per_outcome(gold, predicted)
    upheld, withdrawn, undecided = (scores[name] for name in ("upheld", "withdrawn", "not decided"))
    assert (upheld.precision, upheld.recall, upheld.support) == (0.5, pytest.approx(1 / 3), 3)
    assert upheld.f1 == pytest.approx(0.4)
    assert (withdrawn.precision, withdrawn.recall, withdrawn.f1) == (0.5, 1.0, pytest.approx(2 / 3))
    assert (undecided.precision, undecided.recall, undecided.f1, undecided.support) == (0.0, 0.0, 0.0, 1)
    assert scores["macro"].f1 == pytest.approx((0.4 + 2 / 3 + 0) / 3)


def test_the_macro_averages_only_outcomes_with_support():
    scores = test5.f1_per_outcome({"a": "upheld", "b": "upheld"}, {"a": "upheld", "b": "withdrawn"})
    assert scores["withdrawn"].support == 0 and scores["not decided"].support == 0
    assert scores["macro"].f1 == pytest.approx(scores["upheld"].f1)
    assert scores["macro"].recall == pytest.approx(0.5) and scores["macro"].precision == pytest.approx(1.0)
    assert "macro average over the outcomes with a labeled violation" in test5.render(
        test5.run({"a": "upheld"}, {"a": "upheld"}, cases=cases(), dropped=0, quote_checked=0))


def test_the_sheet_has_a_row_per_alleged_violation_and_nothing_from_the_text(tmp_path):
    path = tmp_path / "labels.csv"
    assert test5.write_sheet(path, cases()) == 4
    rows = list(csv.DictReader(path.open()))
    assert list(rows[0]) == ["case", "violation", "citation", "outcome", "where"]
    assert [(r["case"], r["citation"]) for r in rows] == [
        (case_iri("A-1"), "195.452(h)"), (case_iri("A-1"), "49 U.S.C. 60118"), (case_iri("B-2"), "195.402(c)"),
        (case_iri("C-3"), "195.1")]  # by case, the violations as the case lists them
    assert all(r["outcome"] == "" and r["where"] == "" for r in rows)


def test_a_sheet_with_labels_is_never_overwritten(tmp_path):
    path = tmp_path / "labels.csv"
    test5.write_sheet(path, cases())
    text = path.read_text().replace("195.452(h),,", "195.452(h),upheld,", 1)
    path.write_text(text)
    with pytest.raises(test5.SheetHasLabels):
        test5.write_sheet(path, cases())
    assert path.read_text() == text
    path.write_text(text.replace("upheld", ""))
    assert test5.write_sheet(path, cases()) == 4  # a blank sheet may be written again


def test_a_filled_where_cell_also_stops_an_overwrite(tmp_path):
    path = tmp_path / "labels.csv"
    test5.write_sheet(path, cases())
    text = path.read_text().replace("195.452(h),,", "195.452(h),,p. 3", 1)
    path.write_text(text)
    with pytest.raises(test5.SheetHasLabels):
        test5.write_sheet(path, cases())
    assert path.read_text() == text


def test_the_run_scores_labeled_violations_only(tmp_path):
    sheet = tmp_path / "labels.csv"
    test5.write_sheet(sheet, cases())
    a, b = (violation_iri("A-1", "195.452(h)"), violation_iri("B-2", "195.402(c)"))
    text = sheet.read_text().replace(f"{a.rsplit('/', 1)[1]}", f"{a.rsplit('/', 1)[1]}")
    rows = list(csv.DictReader(sheet.open()))
    for row in rows:
        if row["violation"] == a:
            row["outcome"] = "upheld"
        if row["violation"] == b:
            row["outcome"] = "Withdrawn"
    with sheet.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=labels.LABEL_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    result = test5.run(labels.read_labels(sheet), {a: "upheld"}, cases=cases(), dropped=2, quote_checked=5)
    assert result.labeled == 2 and result.total == 4 and result.predicted == 1
    assert result.scores["upheld"].f1 == 1.0 and result.scores["withdrawn"].recall == 0.0
    assert text  # the sheet text is only ever compared, never printed


def test_the_report_holds_counts_and_scores_only(tmp_path):
    from phmsa_kg.extract.orders import PURPOSE, VERSION

    sheet = tmp_path / "labels.csv"
    test5.write_sheet(sheet, cases())
    result = test5.run({}, {}, cases=cases(), dropped=0, quote_checked=0)
    report = test5.render(result)
    assert VERSION in report and "no labels yet" in report.lower() and PURPOSE
    path = tmp_path / "report.md"
    test5.write_report(path, result)
    assert path.read_text() == report
    assert "http" not in report and "id/case" not in report  # no record, and no text


def test_an_empty_run_does_not_divide_by_zero():
    result = test5.run({}, {}, cases=cases(), dropped=0, quote_checked=0)
    assert result.labeled == 0 and result.scores["macro"].f1 == 0.0


def test_a_tried_prompt_is_scored_beside_the_current_one_with_the_tuning_caveat():
    from phmsa_kg.extract.orders import VERSION

    a, b = violation_iri("A-1", "195.452(h)"), violation_iri("B-2", "195.402(c)")
    result = test5.run({a: "upheld", b: "withdrawn"}, {a: "upheld", b: "withdrawn"}, cases=cases(), dropped=0,
                       quote_checked=2, tried={"order-outcomes-v9": {a: "withdrawn", b: "withdrawn"},
                                               "order-outcomes-empty": {}})
    assert set(result.tried) == {"order-outcomes-v9"}  # a prompt with no cached readings is left out
    tried = result.tried["order-outcomes-v9"]
    assert tried.scores["upheld"].f1 == 0.0 and tried.correct == 1 and tried.false_withdrawn == 1
    assert result.current.correct == 2 and result.current.false_withdrawn == 0
    report = test5.render(result)
    assert "## Other prompts tried" in report and "| `order-outcomes-v9` | 0.33 |" in report
    assert f"| `{VERSION}` (current) | 1.00 |" in report and "| 2 of 2 | 0 |" in report and "| 1 of 2 | 1 |" in report
    assert "optimistic" in report
    plain = test5.run({a: "upheld"}, {a: "upheld"}, cases=cases(), dropped=0, quote_checked=1)
    assert plain.current is None and "## Other prompts tried" not in test5.render(plain)
