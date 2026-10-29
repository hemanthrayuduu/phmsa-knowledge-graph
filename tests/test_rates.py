from datetime import date

import pandas as pd
import pytest
import yaml

from phmsa_kg import config
from phmsa_kg.analytics.rates import DECADES_KNOWN, decade_coverage, decade_rates
from phmsa_kg.analytics.units import load_facts
from phmsa_kg.ask import ask_neo4j_cq4
from phmsa_kg.facts.models import DecadeMileage, FactSet, Incident
from phmsa_kg.ids import cause_iri, incident_iri, mileage_iri, operator_iri
from phmsa_kg.load.neo4j_loader import load, to_rows


def incident(report: str, day: date, installed: int | None, *, system: str = "hl", state: str = "TX",
             line_pipe: bool = True) -> Incident:
    return Incident(iri=incident_iri("hl" if system == "hl" else "gt", report), file="hl" if system == "hl" else "gt",
                    system=system, report_number=report, operator_iri=operator_iri(1), date=day, state=state,
                    line_pipe=line_pipe, cause_iri=cause_iri("CORROSION FAILURE"), fatalities=0, injuries=0,
                    cost_1984=0.0, barrels=None, hvl=False, fire=False, explosion=False,
                    phmsa_significant_flag=False, gathering_type="a" if system == "gg" else None,
                    installation_year=installed)


def miles(system: str, year: int, state: str, by_decade: dict[str, float]) -> DecadeMileage:
    return DecadeMileage(iri=mileage_iri(system, 1, year, state), system=system, operator_iri=operator_iri(1),
                         year=year, state=state, miles=sum(by_decade.values()), onshore_miles=sum(by_decade.values()),
                         by_decade=by_decade, reports=["1"])


@pytest.fixture
def edge_facts() -> FactSet:
    """Hazardous liquid and gas incidents and miles at the edges of the window, the state and the system."""
    return FactSet(
        operators=[],
        incidents=[
            incident("1", date(2015, 6, 1), 1955),
            incident("2", date(2016, 6, 1), 1955),
            incident("3", date(2015, 6, 1), 1955, state="MI"),
            incident("4", date(2020, 6, 1), 1925),
            incident("5", date(2025, 12, 31), 2012),  # the last day of the window
            incident("6", date(2010, 1, 1), 2012),  # the first day of the window
            incident("7", date(2009, 12, 31), 1955),  # before the window
            incident("8", date(2026, 1, 1), 1955),  # after it: the miles stop at 2025
            incident("9", date(2015, 6, 1), None),  # no installation year: in the coverage, not in the table
            incident("10", date(2015, 6, 1), 1955, line_pipe=False),  # not line pipe: nowhere
            incident("11", date(2020, 6, 1), 1925, system="gt"),
            incident("12", date(2021, 6, 1), 1955, system="gt"),
            incident("13", date(2020, 6, 1), 1955, system="gg"),  # gas gathering: never counted for gt
            incident("14", date(2020, 6, 1), None, system="gt"),
        ],
        mileage=[
            miles("hl", 2015, "TX", {"pre-1940": 100.0, "1950s": 200.0, "2010s": 50.0, "unknown": 25.0}),
            miles("hl", 2016, "TX", {"1950s": 200.0}),
            miles("hl", 2015, "MI", {"1950s": 300.0}),
            miles("hl", 2009, "TX", {"1950s": 999.0}),  # outside the window
            miles("hl", 2026, "TX", {"1950s": 999.0}),
            miles("gt", 2020, "TX", {"pre-1940": 400.0, "1950s": 100.0}),
            miles("gt", 2021, "TX", {"1950s": 100.0}),
            miles("gg-a", 2020, "TX", {"1950s": 5000.0}),  # gathering miles: never counted for gt
        ])


def expected(rows: dict[str, tuple[int, float]]) -> pd.DataFrame:
    """Incidents and mile-years by decade, with the rate worked out by hand; the other decades have neither."""
    frame = pd.DataFrame({"incidents": 0, "mile_years": 0.0, "rate": float("nan")},
                         index=pd.Index(DECADES_KNOWN, name="decade"))
    for decade, (incidents, mile_years) in rows.items():
        frame.loc[decade] = [incidents, mile_years, 1000 * incidents / mile_years]
    return frame.astype({"incidents": int})


def test_decade_rates_at_the_edges(edge_facts):
    pd.testing.assert_frame_equal(
        decade_rates(edge_facts, "hl"),
        expected({"pre-1940": (1, 100.0), "1950s": (3, 700.0), "2010s": (2, 50.0)}))  # 10.0, 4.2857, 40.0
    pd.testing.assert_frame_equal(
        decade_rates(edge_facts, "hl", state="TX"),
        expected({"pre-1940": (1, 100.0), "1950s": (2, 400.0), "2010s": (2, 50.0)}))  # 10.0, 5.0, 40.0
    pd.testing.assert_frame_equal(
        decade_rates(edge_facts, "gt"), expected({"pre-1940": (1, 400.0), "1950s": (1, 200.0)}))  # 2.5, 5.0
    assert decade_coverage(edge_facts, "hl") == (6, 7)
    assert decade_coverage(edge_facts, "hl", state="TX") == (5, 6)
    assert decade_coverage(edge_facts, "gt") == (2, 3)  # the gathering incident is not counted


@pytest.mark.neo4j
def test_cq4_cypher_matches_python(neo4j_driver, edge_facts):
    mapping = yaml.safe_load(config.MAPPING_FILE.read_text())
    nodes, rels = to_rows(edge_facts, {}, mapping)
    load(nodes, rels, neo4j_driver, mapping)
    for system, state in (("hl", None), ("hl", "TX"), ("hl", "MI"), ("gt", None), ("gt", "TX")):
        rows = ask_neo4j_cq4(neo4j_driver, system, state)
        assert [row["decade"] for row in rows] == list(DECADES_KNOWN)
        found = pd.DataFrame(rows).set_index("decade").astype({"incidents": int, "mile_years": float, "rate": float})
        pd.testing.assert_frame_equal(found, decade_rates(edge_facts, system, state), check_exact=False)


@pytest.mark.data
def test_decade_rates_on_the_build():
    facts = load_facts()
    rates = decade_rates(facts, "gt")
    for decade, incidents, mile_years, rate in (("pre-1940", 57, 122_049, 0.467), ("1990s", 38, 477_255, 0.080)):
        assert rates.loc[decade, "incidents"] == incidents
        assert rates.loc[decade, "mile_years"] == pytest.approx(mile_years, abs=1)
        assert rates.loc[decade, "rate"] == pytest.approx(rate, abs=0.0005)
    hl = decade_rates(facts, "hl").loc["2010s"]
    assert hl["incidents"] == 300 and hl["mile_years"] == pytest.approx(482_485, abs=1)
    assert hl["rate"] == pytest.approx(0.622, abs=0.0005)
