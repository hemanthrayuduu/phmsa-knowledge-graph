"""Ranking metrics, and the evaluation of one ranking against the outcomes: units are ranked within each state and
system, and each ranking is scored against that window's positives."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from statistics import fmean

import pandas as pd

from phmsa_kg.analytics.units import positives

SCORED_SYSTEMS = ("hl", "gt")  # gas gathering isn't scored (design decision D38)
MIN_MILES = 100  # a unit is scored from this many miles of onshore line pipe


def precision_at_k(ranked: list, relevant: set, k: int = 10) -> float:
    return sum(item in relevant for item in ranked[:k]) / k


def _dcg(gains: list[float]) -> float:
    return sum(gain / math.log2(rank + 1) for rank, gain in enumerate(gains, start=1))


def ndcg_at_k(ranked: list, gains: dict, k: int = 10) -> float:
    """DCG = sum of gain_i / log2(i + 1) for ranks i from 1, over the ideal ordering's DCG; 0.0 when that is 0."""
    ideal = _dcg(sorted(gains.values(), reverse=True)[:k])
    return _dcg([gains.get(item, 0.0) for item in ranked[:k]]) / ideal if ideal > 0 else 0.0


def _rankings(scores: pd.Series, features: pd.DataFrame, rates: pd.Series,
              positive_of: Callable[[pd.Series, pd.Series], set], min_miles: float,
              min_units: int) -> Iterator[tuple[list, set, dict]]:
    """For each (state, system) pair that can be ranked: its units best score first, its positives, and the units'
    outcome rates. Only units with `miles >= min_miles` in a scored system are in play, and the positives come from
    that whole set: a ranker that leaves a unit unscored ranks it last, it doesn't change what counts as a hit."""
    systems_of = features.index.get_level_values(0).isin(SCORED_SYSTEMS)
    big = features.index[(features["miles"] >= min_miles).to_numpy() & systems_of]
    outcome = rates.reindex(big).fillna(0.0)  # a unit without an outcome rate has a rate of 0
    positive = positive_of(outcome, pd.Series(big.get_level_values(0), index=big))
    table = pd.DataFrame({"score": scores.reindex(big), "rate": outcome}).sort_index()
    for _pair, group in table.groupby(level=[2, 0]):  # a unit is (system, operator_id, state)
        relevant = positive.intersection(group.index)
        if len(group) < min_units or not relevant:
            continue
        ranked = list(group.sort_values("score", ascending=False, kind="stable").index)  # ties by unit; no score last
        yield ranked, relevant, group["rate"].to_dict()


def evaluate(scores: pd.Series, features: pd.DataFrame, rates: pd.Series, min_miles: float = MIN_MILES,
             min_units: int = 10) -> dict:
    """Precision and nDCG at 10, averaged over the (state, system) pairs that can be ranked.

    Only units with `miles >= min_miles` in a scored system (`hl`, `gt`) are scored, and the positives (the top tenth
    of each system nationally by outcome rate) are taken among those units, whatever a ranker scored. A pair is ranked
    when it keeps at least `min_units` scored units and one positive; its units are ordered by score (ties by unit),
    and their outcome rates are the gains. A unit without an outcome rate has a rate of 0.
    """
    precision: list[float] = []
    ndcg: list[float] = []
    for ranked, relevant, gains in _rankings(scores, features, rates, positives, min_miles, min_units):
        precision.append(precision_at_k(ranked, relevant))
        ndcg.append(ndcg_at_k(ranked, gains))
    return {"pairs": len(precision), "precision_at_10": fmean(precision) if precision else 0.0,
            "ndcg_at_10": fmean(ndcg) if ndcg else 0.0}


def any_incident_precision(scores: pd.Series, features: pd.DataFrame, rates: pd.Series, min_miles: float = MIN_MILES,
                           min_units: int = 10) -> float:
    """The sanity check: precision at 10 when a hit is any unit with a significant incident in the window. It is
    averaged over the same (state, system) pairs as `evaluate`'s, so a report's pair count holds for every column.
    Big units are right by being big, which is why this isn't the target."""
    found = [precision_at_k(ranked, {unit for unit, rate in gains.items() if rate > 0})
             for ranked, _relevant, gains in _rankings(scores, features, rates, positives, min_miles, min_units)]
    return fmean(found) if found else 0.0
