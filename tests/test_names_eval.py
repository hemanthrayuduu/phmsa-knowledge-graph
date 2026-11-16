"""Test 3: name resolution. Operators go through the lookup agents use and are scored against the true IDs; an
ambiguous lookup is no answer, not a wrong one. Manufacturers: the frozen draft against the maintainer's review."""

import csv

import pytest

from phmsa_kg import config
from phmsa_kg.evaluation import test3


def lookup_of(table):
    """A stand-in for find_operator: name -> the values of its evidence item."""
    def lookup(name):
        candidates = [{"operator_id": i} for i in table.get(name, [])]
        return {"found": bool(candidates), "candidates": candidates, "ambiguous": len(candidates) > 1}
    return lookup


def test_operator_name_resolution_scores():
    names = {"ACME PIPE": {1}, "ACME PIPELINE CO": {1}, "BETA GAS": {2}, "GAMMA": {3}, "DELTA": {4}, "ODD": {5}}
    table = {"ACME PIPE": [1],  # right
             "ACME PIPELINE CO": [1],  # right
             "BETA GAS": [9],  # a wrong answer
             "GAMMA": [3, 6],  # ambiguous: no answer, though the truth is among them
             "ODD": [5]}  # right; DELTA is not found at all
    score = test3.operator_scores(names, lookup_of(table))
    assert (score.names, score.answered, score.correct, score.ambiguous, score.not_found) == (6, 4, 3, 1, 1)
    assert score.precision == pytest.approx(3 / 4)  # of the IDs returned, the share right
    assert score.recall == pytest.approx(3 / 6)  # of the names, the share that returned the right ID
    assert score.ambiguous_holds_truth == 1  # reported apart


def test_a_spelling_filed_by_two_operators_is_right_for_either():
    score = test3.operator_scores({"SAME NAME": {1, 2}}, lookup_of({"SAME NAME": [2]}))
    assert (score.correct, score.answered) == (1, 1)


def test_operator_scores_with_nothing_answered():
    score = test3.operator_scores({"A": {1}}, lookup_of({"A": [1, 2]}))
    assert score.precision == 0.0 and score.recall == 0.0 and score.ambiguous == 1


def test_manufacturer_scores_against_a_review():
    draft = {"A O SMITH": "A O SMITH", "A O SMITH COMPANY": "A O SMITH", "ACME": "ACME", "ACME TUBE": "ACME TUBE",
             "SHARED": "ACME", "NOT KNOWN": "NOT KNOWN", "LONE": ""}
    reviewed = {"A O SMITH": "A O SMITH", "A O SMITH COMPANY": "A O SMITH", "ACME": "ACME",
                "ACME TUBE": "ACME", "SHARED": "ACME", "NOT KNOWN": "", "LONE": "LONE"}
    score = test3.manufacturer_scores(draft, reviewed)
    # the draft's names: A O SMITH, ACME, ACME TUBE, NOT KNOWN; the review keeps A O SMITH and ACME (ACME TUBE merged
    # into ACME, NOT KNOWN is no manufacturer)
    assert (score.draft_names, score.kept_names) == (4, 2) and score.precision == pytest.approx(0.5)
    # spellings that name a manufacturer by the review: 6 (all but NOT KNOWN); the draft mapped 5 of them (not LONE)
    assert (score.named, score.mapped) == (6, 5) and score.recall == pytest.approx(5 / 6)
    assert score.same_name == 4  # of the 5 mapped: ACME TUBE differs


def test_manufacturer_scores_ignore_spellings_the_review_lacks():
    score = test3.manufacturer_scores({"A": "A"}, {})
    assert (score.named, score.draft_names, score.kept_names) == (0, 1, 0) and score.recall == 0.0


def test_the_frozen_draft_is_an_exact_copy_of_the_table_before_review():
    draft = config.ROOT / "data" / "lookups" / "manufacturers.draft.csv"
    assert draft.exists() and draft.read_bytes().startswith(b"# draft: reviewed by the maintainer")
    rows = test3.read_table(draft)
    assert rows["A O SMITH COMPANY"] == "A O SMITH" and rows["?"] == ""


def test_read_table_skips_the_note_and_reads_names(tmp_path):
    path = tmp_path / "t.csv"
    path.write_text("# note\nspelling,name\nX,Y\nZ,\n")
    assert test3.read_table(path) == {"X": "Y", "Z": ""}
    assert next(iter(csv.reader(path.open()))) == ["# note"]


def test_the_report_waits_for_the_review():
    operators = test3.operator_scores({"A": {1}}, lookup_of({"A": [1]}))
    text = test3.render(operators, None)
    assert "pending" in text.lower() and "manufacturers.draft.csv" in text
    reviewed = test3.render(operators, test3.manufacturer_scores({"A": "A"}, {"A": "A"}))
    assert "pending" not in reviewed.lower() and "Precision" in reviewed


def test_variants_are_generated_by_rule_and_skip_unchanged_spellings():
    names = {"Acme Pipeline, L.L.C.": {1}, "ACME GAS": {2}, "Smith & Sons Inc.": {3}, "Jones and Co": {4}}
    found = test3.name_variants(names)
    assert set(found) == {"lower case", "punctuation removed", "legal suffix dropped", "ampersand swapped"}
    assert found["lower case"] == {"acme pipeline, l.l.c.": {1}, "acme gas": {2}, "smith & sons inc.": {3},
                                   "jones and co": {4}}
    assert found["punctuation removed"] == {"Acme Pipeline LLC": {1}, "Smith Sons Inc": {3}}  # ACME GAS: unchanged
    assert found["legal suffix dropped"] == {"Acme Pipeline": {1}, "Smith & Sons": {3}, "Jones and": {4}}
    assert found["ampersand swapped"] == {"Smith and Sons Inc.": {3}, "Jones & Co": {4}}


def test_a_variant_two_names_share_is_right_for_either():
    found = test3.name_variants({"Foo Inc": {1}, "Foo LLC": {2}})
    assert found["legal suffix dropped"] == {"Foo": {1, 2}}


def test_the_report_says_the_indexed_numbers_are_a_ceiling_and_shows_the_variants():
    operators = test3.operator_scores({"A": {1}}, lookup_of({"A": [1]}))
    variants = {"lower case": operators}
    text = test3.render(operators, None, variants=variants)
    assert "ceiling" in text.lower() and "indexed spellings" in text.lower()
    assert "planner typing" not in text
    assert "lower case" in text and "Variants" in text
