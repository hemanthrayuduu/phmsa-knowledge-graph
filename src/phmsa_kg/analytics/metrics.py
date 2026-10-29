"""Ranking metrics, and the evaluation of one ranking against the outcomes: units are ranked within each state and
system, and each ranking is scored against that window's positives."""

from __future__ import annotations

import math
from statistics import fmean

import pandas as pd

from phmsa_kg.analytics.units import positives


def precision_at_k(ranked: list, relevant: set, k: int = 10) -> float:
    return sum(item in relevant for item in ranked[:k]) / k


def _dcg(gains: list[float]) -> float:
    return sum(gain / math.log2(rank + 1) for rank, gain in enumerate(gains, start=1))


def ndcg_at_k(ranked: list, gains: dict, k: int = 10) -> float:
    """DCG = sum of gain_i / log2(i + 1) for ranks i from 1, over the ideal ordering's DCG; 0.0 when that is 0."""
    ideal = _dcg(sorted(gains.values(), reverse=True)[:k])
    return _dcg([gains.get(item, 0.0) for item in ranked[:k]]) / ideal if ideal > 0 else 0.0


def evaluate(scores: pd.Series, features: pd.DataFrame, rates: pd.Series, min_miles: float = 100,
             min_units: int = 10) -> dict:
    """Precision and nDCG at 10, averaged over the (state, system) pairs that can be ranked.

    Only units with `miles >= min_miles` are scored, and the positives (the top tenth of each system nationally by
    outcome rate) are taken among those units. A pair is ranked when it keeps at least `min_units` scored units and
    one positive; its units are ordered by score (ties by unit), and their outcome rates are the gains. A unit
    without an outcome rate has a rate of 0.
    """
    big = features.index[features["miles"] >= min_miles]
    scored = scores.reindex(big).dropna()
    outcome = rates.reindex(scored.index).fillna(0.0)
    # a unit is (system, operator_id, state)
    systems = pd.Series(scored.index.get_level_values(0), index=scored.index)
    positive = positives(outcome, systems)
    table = pd.DataFrame({"score": scored, "rate": outcome}).sort_index()
    precision: list[float] = []
    ndcg: list[float] = []
    for _pair, group in table.groupby(level=[2, 0]):
        relevant = positive.intersection(group.index)
        if len(group) < min_units or not relevant:
            continue
        ranked = list(group.sort_values("score", ascending=False, kind="stable").index)
        precision.append(precision_at_k(ranked, relevant))
        ndcg.append(ndcg_at_k(ranked, group["rate"].to_dict()))
    return {"pairs": len(precision), "precision_at_10": fmean(precision) if precision else 0.0,
            "ndcg_at_10": fmean(ndcg) if ndcg else 0.0}
