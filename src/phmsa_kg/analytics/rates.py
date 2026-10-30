"""CQ4 in Python: line-pipe incident rates per 1,000 mile-years by the decade the item involved was installed.

The Cypher in queries/cq4.cypher answers the same question from Neo4j, and the tests check the two against each other.
An incident belongs to a decade by its own installation year, which is when the item involved was installed: often a
valve, pig trap, flange or fitting rather than the pipe. A mile-year is one onshore mile of pipe reported in one report
year, in the decade that pipe was installed (the annual reports' Part I and Part J). So the newer decades set equipment
installed then against pipe installed then, and their rates are not the pipe's own.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Literal

import pandas as pd

from phmsa_kg.analytics.units import FIRST_YEAR, LATEST_YEAR
from phmsa_kg.facts.models import FactSet, Incident
from phmsa_kg.ingest.mileage import DECADES

DECADES_KNOWN = tuple(decade for decade in DECADES if decade != "unknown")


def decade_of(year: int) -> str:
    return "pre-1940" if year < 1940 else f"{year // 10 * 10}s"


def _line_pipe(facts: FactSet, system: str, state: str | None, first_year: int, last_year: int) -> list[Incident]:
    """The system's line-pipe incidents dated from 1 January of the first year to 31 December of the last."""
    start, end = date(first_year, 1, 1), date(last_year, 12, 31)
    return [i for i in facts.incidents
            if i.line_pipe and i.system == system and start <= i.date <= end and (state is None or i.state == state)]


def decade_coverage(facts: FactSet, system: Literal["hl", "gt"], state: str | None = None,
                    first_year: int = FIRST_YEAR, last_year: int = LATEST_YEAR) -> tuple[int, int]:
    """(line-pipe incidents with an installation year, all line-pipe incidents) in the window."""
    found = _line_pipe(facts, system, state, first_year, last_year)
    return sum(i.installation_year is not None for i in found), len(found)


def decade_rates(facts: FactSet, system: Literal["hl", "gt"], state: str | None = None,
                 first_year: int = FIRST_YEAR, last_year: int = LATEST_YEAR) -> pd.DataFrame:
    """Incidents, mile-years and incidents per 1,000 mile-years, by decade (the rate is NaN without mile-years).

    Incidents are the window's line-pipe incidents with an installation year. Mile-years are the system's onshore
    miles in each decade over the report years in the window, the miles with no known decade left out.
    """
    incidents = Counter(decade_of(i.installation_year) for i in _line_pipe(facts, system, state, first_year, last_year)
                        if i.installation_year is not None)
    mile_years = dict.fromkeys(DECADES_KNOWN, 0.0)
    for m in facts.mileage:
        if m.system == system and first_year <= m.year <= last_year and (state is None or m.state == state):
            for decade in DECADES_KNOWN:
                mile_years[decade] += m.by_decade.get(decade, 0.0)
    frame = pd.DataFrame({"incidents": [incidents[d] for d in DECADES_KNOWN],
                          "mile_years": [mile_years[d] for d in DECADES_KNOWN]},
                         index=pd.Index(DECADES_KNOWN, name="decade"))
    frame["rate"] = 1000 * frame["incidents"] / frame["mile_years"].where(frame["mile_years"] > 0)
    return frame
