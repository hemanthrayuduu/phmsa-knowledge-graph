import math
from datetime import date

import pandas as pd
import pytest

from phmsa_kg.analytics.metrics import any_incident_precision, evaluate, ndcg_at_k, precision_at_k
from phmsa_kg.analytics.units import outcome_rates, report_year, unit_features
from phmsa_kg.facts.models import Case, Cause, DecadeMileage, FactSet, Incident, Operator
from phmsa_kg.ids import case_iri, cause_iri, incident_iri, mileage_iri, operator_iri

OPERATOR = 11169
CORROSION = cause_iri("CORROSION FAILURE")
EXTERNAL = cause_iri("CORROSION FAILURE", "EXTERNAL CORROSION")
OTHER = cause_iri("EXCAVATION DAMAGE")


def mileage(year, onshore, state="TX", system="hl", by_decade=None):
    return DecadeMileage(iri=mileage_iri(system, OPERATOR, year, state), system=system,
                         operator_iri=operator_iri(OPERATOR), year=year, state=state, miles=onshore,
                         onshore_miles=onshore, by_decade=by_decade or {})


def incident(report, day, line_pipe=True, cause=OTHER, state="TX", system="hl"):
    """A line-pipe incident belongs to its system's mileage record for that year (2025 for later years)."""
    unit = mileage_iri(system, OPERATOR, min(day.year, 2025), state) if line_pipe else None
    return Incident(iri=incident_iri(system, report), file=system, system=system, report_number=report,
                    operator_iri=operator_iri(OPERATOR), date=day, state=state, line_pipe=line_pipe, cause_iri=cause,
                    fatalities=0, injuries=0, cost_1984=0.0, barrels=None, hvl=False, fire=False, explosion=False,
                    phmsa_significant_flag=False, mileage_unit_iri=unit)


def case(cpf, opened):
    return Case(iri=case_iri(cpf), cpf=cpf, operator_iri=operator_iri(OPERATOR), case_type="Compliance Order",
                opened=opened)


def facts_with(records, incidents=(), cases=()):
    """One operator, its mileage records, incidents and cases."""
    return FactSet(operators=[Operator(iri=operator_iri(OPERATOR), operator_id=OPERATOR)],
                   causes=[Cause(iri=CORROSION, label="CORROSION FAILURE"),
                           Cause(iri=EXTERNAL, label="EXTERNAL CORROSION", broader_iri=CORROSION),
                           Cause(iri=OTHER, label="EXCAVATION DAMAGE")],
                   incidents=list(incidents), cases=list(cases), mileage=list(records))


def test_features_count_only_line_pipe_before_as_of():
    records = [mileage(2019, 100), mileage(2020, 300, by_decade={"1950s": 90, "1980s": 150, "unknown": 60}),
               mileage(2020, 100, state="LA"), mileage(2020, 0, state="OK"),
               mileage(2021, 999)]  # the 2021 report is not due until 2022-06-15: its miles are not known yet
    corroded = incident("1", date(2020, 3, 1), cause=EXTERNAL)
    plain = incident("2", date(2021, 2, 1))
    later = incident("3", date(2021, 9, 1))
    not_line_pipe = incident("4", date(2020, 5, 1), line_pipe=False)
    cases = [case("old", date(2016, 6, 30)), case("in", date(2018, 1, 15)), case("edge", date(2021, 6, 30)),
             case("after", date(2021, 9, 1))]
    facts = facts_with(records, [corroded, plain, later, not_line_pipe], cases)
    features = unit_features(facts, {corroded.iri, later.iri, not_line_pipe.iri}, date(2021, 6, 30))
    assert list(features.index) == [("hl", OPERATOR, "LA"), ("hl", OPERATOR, "TX")]  # no onshore miles in 2020: no unit
    tx = features.loc[("hl", OPERATOR, "TX")]
    assert (tx.incident_count, tx.sig_count, tx.corrosion_count) == (2, 1, 1)
    assert tx.miles == 300 and tx.exposure == pytest.approx(0.4)  # 2019 to 2020, in 1,000 mile-years
    assert tx.sig_rate == pytest.approx(1 / 0.4) and tx.incident_rate == pytest.approx(2 / 0.4)
    assert tx.enforcement_rate == pytest.approx(2 / 0.4)  # two cases in (2016-06-30, 2021-06-30], 400 miles across states
    assert tx.old_pipe_share == pytest.approx(90 / 240)  # the unknown decade is left out
    la = features.loc[("hl", OPERATOR, "LA")]
    assert (la.incident_count, la.old_pipe_share, la.enforcement_rate) == (0, 0, pytest.approx(2 / 0.4))


def test_report_year_is_the_latest_year_whose_filing_deadline_has_passed():
    # gas transmission files by March 15 of the next year (49 CFR 191.17), hazardous liquid by June 15 (195.49)
    for system in ("gt", "hl"):
        assert report_year(system, date(2021, 12, 31)) == 2020
        assert report_year(system, date(2026, 8, 31)) == 2025
        assert report_year(system, date(2030, 1, 1)) == 2025  # capped at the last annual report year
    assert (report_year("gt", date(2022, 4, 1)), report_year("hl", date(2022, 4, 1))) == (2021, 2020)
    assert report_year("gt", date(2022, 3, 15)) == 2021 and report_year("gt", date(2022, 3, 14)) == 2020
    assert report_year("hl", date(2022, 6, 15)) == 2021 and report_year("hl", date(2022, 6, 14)) == 2020
    assert report_year("gg-c", date(2022, 4, 1)) == 2021  # gas gathering files as gas does


def test_features_use_each_systems_report_year():
    def gt(year, onshore):
        return mileage(year, onshore, system="gt")
    facts = facts_with([mileage(2020, 100), mileage(2021, 200), gt(2020, 300), gt(2021, 400)])
    features = unit_features(facts, set(), date(2022, 4, 1))
    assert features.loc[("gt", OPERATOR, "TX"), "miles"] == 400  # the gas 2021 report was due 2022-03-15
    assert features.loc[("hl", OPERATOR, "TX"), "miles"] == 100  # the liquid one is due 2022-06-15


def test_outcome_rate_uses_average_miles():
    records = [mileage(2022, 100), mileage(2023, 300), mileage(2025, 400)]
    inside = incident("1", date(2022, 6, 1))
    outside = incident("2", date(2024, 1, 1))
    rates = outcome_rates(facts_with(records, [inside, outside]), {inside.iri, outside.iri}, date(2022, 1, 1),
                          date(2023, 12, 31))
    assert rates[("hl", OPERATOR, "TX")] == pytest.approx(2.5, abs=0.01)  # 1 / (0.2 thousand miles * 2 years)
    late = incident("3", date(2026, 3, 1))  # 2026 has no annual report: its miles are 2025's
    start, end = date(2026, 1, 1), date(2026, 8, 31)
    rates = outcome_rates(facts_with(records, [late]), {late.iri}, start, end)
    assert rates[("hl", OPERATOR, "TX")] == pytest.approx(1 / (0.4 * ((end - start).days + 1) / 365.25))


def test_outcome_window_is_inclusive_of_both_ends():
    one = incident("1", date(2022, 1, 1))
    rates = outcome_rates(facts_with([mileage(2022, 1000)], [one]), {one.iri}, date(2022, 1, 1), date(2022, 12, 31))
    assert rates[("hl", OPERATOR, "TX")] == pytest.approx(1 / 1.0 / (365 / 365.25))  # 365 days, not 364


def test_outcome_miles_average_only_the_years_a_unit_reported():
    unit = ("hl", OPERATOR, "TX")
    one = incident("1", date(2022, 6, 1))
    rates = outcome_rates(facts_with([mileage(2022, 100)], [one]), {one.iri}, date(2022, 1, 1), date(2023, 12, 31))
    assert rates[unit] == pytest.approx(5.0, abs=0.02)  # 1 / (0.1 thousand miles * 2 years): 2023 isn't counted as 0
    late = incident("2", date(2025, 6, 1))
    start, end = date(2024, 1, 1), date(2026, 8, 31)  # report years 2024 and 2025, 2025 once
    rates = outcome_rates(facts_with([mileage(2024, 100), mileage(2025, 300)], [late]), {late.iri}, start, end)
    assert rates[unit] == pytest.approx(1 / (0.2 * ((end - start).days + 1) / 365.25))


def test_small_units_arent_scored():
    def pair(system, n):  # n units in Texas; the last has 50 miles, the highest score and the highest rate
        index = pd.MultiIndex.from_tuples([(system, op, "TX") for op in range(1, n + 1)],
                                          names=["system", "operator_id", "state"])
        miles = pd.Series([500.0] * (n - 1) + [50.0], index=index)
        scores = pd.Series([float(n - i) for i in range(n - 1)] + [100.0], index=index)
        return index, miles, scores

    hl, hl_miles, hl_scores = pair("hl", 12)
    gt, gt_miles, gt_scores = pair("gt", 10)
    rates = pd.Series(0.0, index=hl.append(gt))
    for unit, rate in {("hl", 9, "TX"): 5.0, ("hl", 10, "TX"): 4.0, ("hl", 12, "TX"): 9.0,
                       ("gt", 1, "TX"): 3.0, ("gt", 10, "TX"): 8.0}.items():
        rates[unit] = rate
    features = pd.DataFrame({"miles": pd.concat([hl_miles, gt_miles])})
    result = evaluate(pd.concat([hl_scores, gt_scores]), features, rates)
    # hl: 11 scored units, so 2 positives (units 9 and 10); gt keeps 9 scored units and is dropped
    ideal = 5 / 1 + 4 / math.log2(3)
    assert result == {"pairs": 1, "precision_at_10": 0.2,
                      "ndcg_at_10": pytest.approx((5 / math.log2(10) + 4 / math.log2(11)) / ideal)}


def test_any_incident_precision_averages_over_the_pairs_evaluate_ranks():
    index = pd.MultiIndex.from_tuples([("hl", op, state) for state in ("TX", "OK") for op in range(1, 13)],
                                      names=["system", "operator_id", "state"])
    rates = pd.Series(0.0, index=index)
    for operator, rate in {12: 9.0, 11: 8.0, 10: 7.0}.items():  # the 3 correct picks nationally are all in Texas
        rates[("hl", operator, "TX")] = rate
    for operator in (12, 11):
        rates[("hl", operator, "OK")] = 1.0  # Oklahoma has incidents, but no correct pick
    scores = pd.Series([float(unit[1]) for unit in index], index=index)
    features = pd.DataFrame({"miles": 500.0}, index=index)
    assert evaluate(scores, features, rates)["pairs"] == 1
    # Texas only: 3 of its top 10 had an incident. Averaging Oklahoma's 2 in 10 as well would give 0.25.
    assert any_incident_precision(scores, features, rates) == pytest.approx(0.3)


def test_every_ranker_faces_the_same_positives():
    index = pd.MultiIndex.from_tuples([("hl", op, "TX") for op in range(1, 13)],
                                      names=["system", "operator_id", "state"])
    rates = pd.Series([float(op) for op in range(1, 13)], index=index)  # a higher unit number is riskier
    features = pd.DataFrame({"miles": 500.0}, index=index)
    scores = pd.Series([float(op) for op in range(1, 12)], index=index[:11])  # unit 12 has no score: it ranks last
    result = evaluate(scores, features, rates)
    # The positives are the top tenth of all 12 scored units (11 and 12), not of the 11 this ranker happened to score
    # (10 and 11), so only unit 11 is among its top 10.
    assert result["pairs"] == 1 and result["precision_at_10"] == 0.1


def test_metrics_by_hand():
    assert precision_at_k(["a", "b", "c"], {"a", "c"}, k=2) == 0.5
    assert ndcg_at_k(["b", "a"], {"a": 3, "b": 1}, k=2) == pytest.approx((1 + 3 / math.log2(3))
                                                                      / (3 + 1 / math.log2(3)))
