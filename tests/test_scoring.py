"""Test 6's scoring rules (Decision 3), on hand-made pairs."""

import pytest

from phmsa_kg.agents.brief import AnswerResult
from phmsa_kg.evaluation.scoring import score


def result(kind, items=(), value=None):
    return AnswerResult(kind=kind, items=list(items), value=value)


def gold(kind, items=(), value=None):
    return {"kind": kind, "items": list(items), "value": value}


def test_list_is_f1_over_the_items():
    g = gold("list", ["195.551", "195.553", "195.555", "195.557"])
    assert score(result("list", ["195.551", "195.553", "195.555", "195.557"]), g) == 1.0
    assert score(result("list", ["195.557", "195.551", "195.555", "195.553"]), g) == 1.0  # order doesn't matter
    assert score(result("list", ["195.551", "195.553"]), g) == pytest.approx(2 * 1.0 * 0.5 / 1.5)
    assert score(result("list", ["195.551", "195.553", "195.555", "195.557", "195.559", "195.561", "195.563",
                                 "195.565"]), g) == pytest.approx(2 * 0.5 * 1.0 / 1.5)
    assert score(result("list", ["195.9"]), g) == 0.0
    assert score(result("list", []), g) == 0.0


def test_list_ignores_case_whitespace_and_repeats():
    g = gold("list", ["Corrosion Failure", "https://x/id/a/0"])
    assert score(result("list", [" corrosion failure ", "https://x/id/a/0", "https://x/id/a/0"]), g) == 1.0


def test_two_empty_lists_agree():
    assert score(result("list", []), gold("list", [])) == 1.0
    assert score(result("list", ["a"]), gold("list", [])) == 0.0


def test_ranking_is_the_overlap_of_the_top_k():
    g = gold("ranking", ["11", "22", "33"])
    assert score(result("ranking", ["11", "22", "33"]), g) == 1.0
    assert score(result("ranking", ["33", "11", "22"]), g) == 1.0  # the order inside the top k isn't scored
    assert score(result("ranking", ["11", "99", "33"]), g) == pytest.approx(2 / 3)
    assert score(result("ranking", ["99", "98", "97", "11", "22", "33"]), g) == 0.0  # only the first k count
    assert score(result("ranking", ["11"]), g) == pytest.approx(1 / 3)
    assert score(result("ranking", ["11", "11", "11"]), g) == pytest.approx(1 / 3)  # a repeat counts once
    assert score(result("ranking", []), g) == 0.0


def test_a_count_must_match_exactly_and_a_rate_within_one_percent():
    assert score(result("number", value=17.0), gold("number", value=17)) == 1.0
    assert score(result("number", value=17.1), gold("number", value=17)) == 0.0
    assert score(result("number", value=0.0), gold("number", value=0)) == 1.0
    assert score(result("number", value=0.001), gold("number", value=0)) == 0.0
    assert score(result("number", value=1.004), gold("number", value=1.0)) == 1.0
    assert score(result("number", value=1.02), gold("number", value=1.0)) == 0.0
    assert score(result("number", value=0.98), gold("number", value=1.0)) == 0.0
    assert score(result("number", value=1.0), gold("number", value=1.0)) == 1.0
    assert score(result("number", value=None), gold("number", value=1.0)) == 0.0


def test_yes_no_matches_exactly():
    assert score(result("yes_no", value=True), gold("yes_no", value=True)) == 1.0
    assert score(result("yes_no", value=False), gold("yes_no", value=False)) == 1.0
    assert score(result("yes_no", value=False), gold("yes_no", value=True)) == 0.0
    assert score(result("yes_no", value=None), gold("yes_no", value=True)) == 0.0
    assert score(result("number", value=1.0), gold("yes_no", value=True)) == 0.0  # a number is not a yes


def test_an_answer_of_another_kind_scores_zero():
    assert score(result("list", ["1", "2"]), gold("ranking", ["1", "2"])) == 0.0
    assert score(result("ranking", ["1"]), gold("list", ["1"])) == 0.0


def test_a_dict_scores_like_a_result():
    assert score({"kind": "yes_no", "items": [], "value": True}, gold("yes_no", value=True)) == 1.0


def test_the_rules_are_written_down():
    from phmsa_kg.evaluation import scoring

    for rule in ("F1", "top k", "exactly", "1%", "yes_no"):
        assert rule in scoring.__doc__


# --- fix round 1 ---

def test_section_and_operator_answers_are_normalised():
    from phmsa_kg import config
    from phmsa_kg.evaluation.scoring import normalize

    forms = ["195.452", "§ 195.452", "§195.452", "49 CFR 195.452", "49 C.F.R. § 195.452", "Section 195.452",
             "Sec. 195.452", "section  195.452", f"{config.ID}cfr/49/195.452"]
    assert {normalize(form) for form in forms} == {"195.452"}
    assert normalize(f"{config.ID}operator/31618") == normalize("31618") == "31618"
    assert normalize(f"{config.ID}cause/corrosion-failure") == normalize("CORROSION  Failure")
    assert normalize(f"{config.ID}cause/material-failure/pump-or-pump-related-equipment") == normalize(
        "PUMP OR PUMP-RELATED EQUIPMENT")
    assert normalize("Secondary Holdings") == "secondary holdings"  # a word that starts with "sec" is left alone


def test_formatting_does_not_cost_a_list_or_a_ranking_its_score():
    from phmsa_kg import config

    g = gold("list", ["195.452", "195.401"])
    assert score(result("list", ["§ 195.452", f"{config.ID}cfr/49/195.401"]), g) == 1.0
    ranked = gold("ranking", ["12", "34"])
    assert score(result("ranking", [f"{config.ID}operator/12", "operator 34".replace("operator ", "")]), ranked) == 1.0
    assert score(result("list", ["49 CFR 195.452"]), gold("list", [f"{config.ID}cfr/49/195.452"])) == 1.0


def test_a_rate_is_also_right_within_half_a_unit_of_its_stated_precision():
    g = {"kind": "number", "items": [], "value": 0.178, "places": 2}
    assert score(result("number", value=0.18), g) == 1.0  # 0.178 rounds to 0.18 at two places
    assert score(result("number", value=0.19), g) == 0.0
    assert score(result("number", value=0.18), gold("number", value=0.178)) == 0.0  # no stated precision: 1% only
    assert score(result("number", value=0.1785), {**g, "places": 3}) == 1.0
    assert score(result("number", value=11), {"kind": "number", "items": [], "value": 11, "places": 3}) == 1.0
    assert score(result("number", value=11.2), {"kind": "number", "items": [], "value": 11, "places": 3}) == 0.0


def test_an_answer_of_only_the_derivable_iri_scores_zero_on_the_cause_gold():
    from phmsa_kg import config

    chunk = f"{config.ID}incident/hl/20180264/narrative/0"
    g = {"kind": "list", "items": ["PUMP OR PUMP-RELATED EQUIPMENT"], "value": None, "evidence": [chunk]}
    assert score(result("list", [chunk]), g) == 0.0
    assert score(result("list", ["Pump or pump-related equipment"]), g) == 1.0
    assert score(result("list", ["Pump or pump-related equipment", chunk]), g) < 1.0  # extras still cost precision
