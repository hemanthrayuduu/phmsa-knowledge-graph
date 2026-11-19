"""Per-unit features as of a date and outcome rates over a window, read from a build's facts.

A unit is a system, an operator and a state: `(system, operator_id, state)`, with the mileage system (`hl`, `gt`,
`gg-a`, `gg-b`, `gg-c`) so gathering never mixes with transmission. "Significant" always means significant by the
project's own rule (the build's significance.json), never PHMSA's flag, which is an answer key.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pandas as pd

from phmsa_kg import config
from phmsa_kg.facts.models import DecadeMileage, FactSet, Incident
from phmsa_kg.ids import cause_iri

Unit = tuple[str, int, str]
UNIT_NAMES = ["system", "operator_id", "state"]
FIRST_YEAR = 2010  # the first annual report year
LATEST_YEAR = 2025  # the last annual report year: later dates use its miles
GAS_DEADLINE = (3, 15)  # a gas report for year Y is due on this month and day of Y + 1 (49 CFR 191.17)
LIQUID_DEADLINE = (6, 15)  # a hazardous liquid report is due on this month and day of Y + 1 (49 CFR 195.49)
OLD_DECADES = ("pre-1940", "1940s", "1950s", "1960s")
ENFORCEMENT_YEARS = 5


def latest_dir(build_dir: Path | None = None) -> Path:
    """The latest build's folder (its name is the build id). Raises FileNotFoundError when nothing has been built."""
    build_dir = Path(build_dir or config.BUILD_DIR)
    return build_dir / (build_dir / "latest.txt").read_text().strip()


def load_facts(build_dir: Path | None = None) -> FactSet:
    return FactSet.model_validate_json((latest_dir(build_dir) / "facts.json").read_text())


def load_significance(build_dir: Path | None = None) -> dict[str, list[str]]:
    """Incident IRI -> the rule's reasons, for the incidents the rule finds significant."""
    return json.loads((latest_dir(build_dir) / "significance.json").read_text())


def _operator_id(operator_iri: str) -> int:
    return int(operator_iri.rsplit("/", 1)[1])


def _unit(record: DecadeMileage) -> Unit:
    return record.system, _operator_id(record.operator_iri), record.state


def _linked(facts: FactSet) -> Iterator[tuple[Incident, Unit]]:
    """Each line-pipe incident that belongs to a mileage unit, with that unit."""
    unit_of = {m.iri: _unit(m) for m in facts.mileage}
    for incident in facts.incidents:
        unit = unit_of.get(incident.mileage_unit_iri) if incident.mileage_unit_iri else None
        if incident.line_pipe and unit is not None:
            yield incident, unit


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


def report_year(system: str, as_of: date) -> int:
    """The latest annual report year whose filing deadline is on or before `as_of`, so its miles were known that day:
    year Y's report is due on March 15 of Y + 1 for gas (`gt`, `gg-*`) and June 15 of Y + 1 for hazardous liquid
    (`hl`). Capped at LATEST_YEAR, the last report year there is."""
    month, day = LIQUID_DEADLINE if system == "hl" else GAS_DEADLINE
    year = as_of.year - 1 if (as_of.month, as_of.day) >= (month, day) else as_of.year - 2
    return min(year, LATEST_YEAR)


def unit_features(facts: FactSet, significant: set[str], as_of: date) -> pd.DataFrame:
    """One row per unit with onshore miles in its system's latest report year Y (`report_year`: the newest annual
    report already due on `as_of`, so a later filing's miles are never used), using only what was known by `as_of`.

    Incidents are counted up to `as_of`; exposure is every onshore mile-year from 2010 to Y, in 1,000 mile-years;
    `enforcement_rate` is the operator's cases opened in the five years up to `as_of` (after the date five years
    earlier, up to and including `as_of`), in all systems, per 1,000 of its onshore miles in the unit's own system in
    year Y, across states.
    """
    year_of = {system: report_year(system, as_of) for system in {m.system for m in facts.mileage}}
    current = [m for m in facts.mileage if m.year == year_of[m.system] and m.onshore_miles > 0]
    miles = {_unit(m): m.onshore_miles for m in current}
    operator_miles: defaultdict[tuple[str, int], float] = defaultdict(float)
    old_share: dict[Unit, float] = {}
    for m in current:
        operator_miles[_unit(m)[:2]] += m.onshore_miles
        known = sum(v for k, v in m.by_decade.items() if k != "unknown")
        old_share[_unit(m)] = sum(m.by_decade.get(k, 0.0) for k in OLD_DECADES) / known if known > 0 else 0.0
    exposure: defaultdict[Unit, float] = defaultdict(float)
    for m in facts.mileage:
        if FIRST_YEAR <= m.year <= year_of[m.system] and _unit(m) in miles:
            exposure[_unit(m)] += m.onshore_miles
    corrosion = {cause_iri("CORROSION FAILURE")} | {c.iri for c in facts.causes
                                                    if c.broader_iri == cause_iri("CORROSION FAILURE")}
    incidents: Counter[Unit] = Counter()
    sig: Counter[Unit] = Counter()
    corroded: Counter[Unit] = Counter()
    for incident, unit in _linked(facts):
        if unit in miles and incident.date <= as_of:
            incidents[unit] += 1
            sig[unit] += incident.iri in significant
            corroded[unit] += incident.cause_iri in corrosion
    since = _years_before(as_of, ENFORCEMENT_YEARS)
    cases: Counter[int] = Counter(_operator_id(c.operator_iri) for c in facts.cases
                                  if since < c.opened <= as_of)
    units = sorted(miles)
    frame = pd.DataFrame({
        "miles": [miles[u] for u in units],
        "exposure": [exposure[u] / 1000 for u in units],
        "incident_count": [incidents[u] for u in units],
        "sig_count": [sig[u] for u in units],
        "corrosion_count": [corroded[u] for u in units],
        "enforcement_rate": [cases[u[1]] / (operator_miles[u[:2]] / 1000) for u in units],
        "old_pipe_share": [old_share[u] for u in units],
    }, index=pd.MultiIndex.from_tuples(units, names=UNIT_NAMES))
    frame["sig_rate"] = frame["sig_count"] / frame["exposure"]
    frame["incident_rate"] = frame["incident_count"] / frame["exposure"]
    return frame[["miles", "exposure", "incident_count", "sig_count", "corrosion_count", "sig_rate", "incident_rate",
                  "enforcement_rate", "old_pipe_share"]]


def outcome_rates(facts: FactSet, significant: set[str], start: date, end: date) -> pd.Series:
    """Significant line-pipe incidents per 1,000 miles per year, by unit, for incidents dated in [start, end].

    The miles are the unit's mean onshore miles over the window's report years in which it has a record with onshore
    miles above 0: the distinct years min(year, 2025) for the calendar years the window touches, each counted once,
    and a year without such a record left out, not counted as 0. The years are ((end - start).days + 1) / 365.25, both ends counted. A unit
    with no reported year in the window has no rate.
    """
    years = {min(y, LATEST_YEAR) for y in range(start.year, end.year + 1)}
    total: defaultdict[Unit, float] = defaultdict(float)
    reported: Counter[Unit] = Counter()
    for m in facts.mileage:
        if m.year in years and m.onshore_miles > 0:
            total[_unit(m)] += m.onshore_miles
            reported[_unit(m)] += 1
    counts = Counter(unit for incident, unit in _linked(facts)
                     if incident.iri in significant and start <= incident.date <= end)
    span = ((end - start).days + 1) / 365.25
    units = sorted(total)
    return pd.Series([counts[u] / (total[u] / reported[u] / 1000) / span for u in units], dtype=float,
                     index=pd.MultiIndex.from_tuples(units, names=UNIT_NAMES), name="outcome_rate")


def positives(rates: pd.Series, systems: pd.Series) -> set:
    """Within each system nationally, the top ceil(0.10 * n) units by rate among those whose rate is above 0.
    `systems` gives each unit's system, on the same index as `rates`."""
    found: set = set()
    for _system, group in rates.sort_index().groupby(systems):
        keep = -(-len(group) // 10)  # ceil(0.10 * n) in integers: 0.1 * 30 is 3.0000000000000004
        found.update(group[group > 0].sort_values(ascending=False, kind="stable").head(keep).index)
    return found
