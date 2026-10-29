"""The risk score: a weighted sum of a unit's standardized features, so each unit's biggest contributions are its
"top factors". Weights are fitted on a training window only, never on the window the model is tested on."""

from __future__ import annotations

import itertools
import math
from datetime import date

import pandas as pd

from phmsa_kg.analytics.metrics import MIN_MILES, SCORED_SYSTEMS, evaluate
from phmsa_kg.analytics.units import load_significance, unit_features
from phmsa_kg.facts.models import FactSet
from phmsa_kg.ids import operator_iri, risk_iri

MODEL_VERSION = "risk-v0.1"
FEATURES = ("shrunk_sig_rate", "shrunk_incident_rate", "enforcement_rate", "old_pipe_share")
PRIORS = (1, 5, 20)  # in 1,000 mile-years: how much exposure the system's national rate counts for
FREE_WEIGHTS = (0.0, 0.5, 1.0)  # the weights searched for every feature but the first, which stays 1
FACTORS = 2  # how many features a unit's top factors name


def _shrunk(features: pd.DataFrame, count: str, prior: float) -> pd.Series:
    """(count + prior * m) / (exposure + prior), where m is the system's national count per 1,000 mile-years."""
    system = features.index.get_level_values(0)
    totals = features[[count, "exposure"]].groupby(system).sum()
    mean = (totals[count] / totals["exposure"]).reindex(system).to_numpy()
    return (features[count] + prior * mean) / (features["exposure"] + prior)


def _standardized(features: pd.DataFrame, prior: float) -> tuple[pd.Series, pd.Series, pd.DataFrame]:
    """The two shrunk rates, and every feature as a z-score within its system.

    The scale (mean and standard deviation) comes from the system's units with `miles >= MIN_MILES` only: smaller
    units get scores too, but don't shape the scale. `enforcement_rate` goes through `log1p` first, because a
    0.002-mile operator with one case would otherwise have 500,000 cases per 1,000 miles and dominate the scale. A
    feature that doesn't vary within a system is 0 for every unit in it.
    """
    sig = _shrunk(features, "sig_count", prior)
    incidents = _shrunk(features, "incident_count", prior)
    values = pd.DataFrame({"shrunk_sig_rate": sig, "shrunk_incident_rate": incidents,
                           "enforcement_rate": features["enforcement_rate"].map(math.log1p),
                           "old_pipe_share": features["old_pipe_share"]})[list(FEATURES)]
    system = features.index.get_level_values(0)
    big = (features["miles"] >= MIN_MILES).to_numpy()
    by_system = values[big].groupby(system[big])
    mean = by_system.mean().reindex(system).set_axis(values.index)
    spread = by_system.std(ddof=0).reindex(system).set_axis(values.index)
    z = ((values - mean) / spread).where(spread > 0, 0.0)
    return sig, incidents, z


def score_units(features: pd.DataFrame, weights: dict[str, float], prior: float) -> pd.DataFrame:
    """`features` with `shrunk_sig_rate`, `shrunk_incident_rate`, `score` and `top_factors` added.

    `score` is the sum of weights[f] * z_f over FEATURES; `top_factors` lists, best first, the (up to two) features
    with the largest positive contributions weights[f] * z_f, ties in the order of FEATURES.
    """
    sig, incidents, z = _standardized(features, prior)
    contributions = z * pd.Series({name: float(weights[name]) for name in FEATURES})
    top = [[name for name, value in sorted(zip(FEATURES, row), key=lambda pair: -pair[1])[:FACTORS] if value > 0]
           for row in contributions.itertuples(index=False)]
    return features.assign(shrunk_sig_rate=sig, shrunk_incident_rate=incidents, score=contributions.sum(axis=1),
                           top_factors=pd.Series(top, index=features.index))


def fit(features: pd.DataFrame, rates: pd.Series) -> tuple[dict[str, float], float]:
    """The weights and prior with the highest nDCG@10 against `rates`, from a training window.

    The prior is searched over PRIORS, `shrunk_sig_rate`'s weight stays 1 and each other weight is searched over
    FREE_WEIGHTS. Ties go to the smaller weights, then the smaller prior.
    """
    others = FEATURES[1:]
    best: tuple | None = None
    for prior in PRIORS:
        _sig, _incidents, z = _standardized(features, prior)
        for combination in itertools.product(FREE_WEIGHTS, repeat=len(others)):
            weights = {FEATURES[0]: 1.0, **dict(zip(others, combination))}
            score = z @ pd.Series(weights)[list(FEATURES)]
            ndcg = evaluate(score, features, rates)["ndcg_at_10"]
            key = (-round(ndcg, 12), sum(combination), prior, combination)
            if best is None or key < best[0]:
                best = (key, weights, float(prior))
    assert best is not None
    return best[1], best[2]


def score_as_of(facts: FactSet, as_of: date, weights: dict[str, float], prior: float) -> pd.DataFrame:
    """Every scored unit (a scored system, with `miles >= MIN_MILES`) as of a date, ranked best score first within its
    state and system (`rank`, from 1), ties by unit."""
    features = unit_features(facts, set(load_significance()), as_of)
    keep = features.index.get_level_values(0).isin(SCORED_SYSTEMS) & (features["miles"] >= MIN_MILES).to_numpy()
    # Every unit is scored, then the scored ones are kept: the shrinkage's national rate m comes from all units,
    # as it does for the model the backtest evaluates.
    scored = score_units(features, weights, prior)[keep].sort_index()  # ties by unit
    scored = scored.sort_values("score", ascending=False, kind="stable")
    scored["rank"] = scored.groupby(level=[0, 2]).cumcount() + 1
    return scored


def rank(facts: FactSet, state: str, system: str, as_of: date, k: int, weights: dict[str, float],
         prior: float) -> pd.DataFrame:
    """The top k scored units in a state and system as of a date, with the operators' names."""
    scored = score_as_of(facts, as_of, weights, prior)
    top = scored[(scored.index.get_level_values(2) == state)
                 & (scored.index.get_level_values(0) == system)].sort_values("rank").head(k)
    names = {op.operator_id: op.name for op in facts.operators}
    return pd.DataFrame({
        "rank": top["rank"].to_numpy(),
        "operator_id": top.index.get_level_values(1),
        "operator": [names.get(op) for op in top.index.get_level_values(1)],
        "miles": top["miles"].to_numpy(), "sig_count": top["sig_count"].to_numpy(),
        "sig_rate": top["sig_rate"].to_numpy(), "enforcement_rate": top["enforcement_rate"].to_numpy(),
        "score": top["score"].to_numpy(), "top_factors": top["top_factors"].to_numpy()})


def assessments(facts: FactSet, as_of: date, weights: dict[str, float], prior: float) -> list[dict]:
    """One row for each scored unit in every state and system, as `save_assessments` takes them."""
    rows = []
    for (system, operator_id, state), unit in score_as_of(facts, as_of, weights, prior).iterrows():
        rows.append({"iri": risk_iri(MODEL_VERSION, as_of, system, operator_id, state),
                     "operator": operator_iri(operator_id), "system": system, "state": state,
                     "operator_id": int(operator_id), "as_of": as_of, "rank": int(unit["rank"]),
                     "score": float(unit["score"]), "top_factors": list(unit["top_factors"]),
                     "model_version": MODEL_VERSION, "miles": float(unit["miles"]),
                     "sig_count": int(unit["sig_count"]), "sig_rate": float(unit["sig_rate"]),
                     "enforcement_rate": float(unit["enforcement_rate"])})
    return rows
