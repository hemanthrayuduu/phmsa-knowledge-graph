from datetime import date

import pandas as pd
import pytest

from phmsa_kg.analytics.metrics import MIN_MILES, SCORED_SYSTEMS
from phmsa_kg.analytics.score import FEATURES, fit, score_as_of, score_units
from phmsa_kg.analytics.units import UNIT_NAMES, load_facts, load_significance, unit_features

NO_WEIGHTS = {feature: 0.0 for feature in FEATURES}


def units(rows, system="hl", state="TX"):
    """A feature table for one state and system: `rows` gives each unit's columns, units are numbered from 1."""
    index = pd.MultiIndex.from_tuples([(system, number, state) for number in range(1, len(rows) + 1)],
                                      names=UNIT_NAMES)
    base = {"miles": 500.0, "exposure": 10.0, "incident_count": 0, "sig_count": 0, "enforcement_rate": 0.0,
            "old_pipe_share": 0.0}
    return pd.DataFrame([{**base, **row} for row in rows], index=index)


def test_shrinkage_pulls_small_units_toward_the_mean():
    small = {"exposure": 0.5, "sig_count": 1}  # raw rate 1 / 0.5 = 2.0
    features = units([small] + [{"exposure": 10.0, "sig_count": 10}] * 4)
    scored = score_units(features, {**NO_WEIGHTS, "shrunk_sig_rate": 1.0}, prior=5)
    mean = 41 / 40.5  # the system's significant incidents per 1,000 mile-years
    shrunk = scored.loc[("hl", 1, "TX"), "shrunk_sig_rate"]
    assert shrunk == pytest.approx((1 + 5 * mean) / (0.5 + 5))
    assert mean < shrunk < 1.5  # well below the raw 2.0, and close to the mean


def test_top_factors_name_the_biggest_contributions():
    features = units([{"enforcement_rate": 50.0}] + [{"enforcement_rate": 0.1}] * 9)
    weights = {"shrunk_sig_rate": 1, "enforcement_rate": 1, "old_pipe_share": 0, "shrunk_incident_rate": 0}
    scored = score_units(features, weights, prior=5)
    assert scored.loc[("hl", 1, "TX"), "top_factors"][0] == "enforcement_rate"
    assert scored["score"].idxmax() == ("hl", 1, "TX")


def test_fit_finds_the_informative_feature():
    features = units([{"enforcement_rate": float(n)} for n in range(1, 61)])  # the rate rises with the unit number
    rates = features["enforcement_rate"].rename("outcome_rate")
    weights, prior = fit(features, rates)
    assert weights["enforcement_rate"] > 0 and weights["shrunk_sig_rate"] == 1
    assert prior in (1, 5, 20)


@pytest.mark.data
def test_backtest_runs_on_the_build():
    from phmsa_kg.analytics.backtest import run_backtest

    try:
        facts = load_facts()
    except FileNotFoundError:
        pytest.skip("no build in data/build (run make build)")
    result = run_backtest(facts)
    for system in ("hl", "gt"):
        assert all(row["pairs"] > 0 for row in result["results"][system].values())
    assert run_backtest(facts) == result


@pytest.mark.data
def test_ranking_scores_equal_the_evaluated_models_scores():
    """Ranking shrinks toward the system's national rate, over every unit, as the backtest's model does."""
    try:
        facts = load_facts()
    except FileNotFoundError:
        pytest.skip("no build in data/build (run make build)")
    weights = {"shrunk_sig_rate": 1.0, "shrunk_incident_rate": 0.5, "enforcement_rate": 0.0, "old_pipe_share": 0.5}
    as_of = date(2026, 8, 31)
    features = unit_features(facts, set(load_significance()), as_of)
    keep = features.index.get_level_values(0).isin(SCORED_SYSTEMS) & (features["miles"] >= MIN_MILES).to_numpy()
    expected = score_units(features, weights, 5)["score"][keep]
    scored = score_as_of(facts, as_of, weights, 5)
    assert set(scored.index) == set(expected.index)
    assert scored["score"].sort_index().to_numpy() == pytest.approx(expected.sort_index().to_numpy())
