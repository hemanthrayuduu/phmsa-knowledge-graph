"""The read-only graph tools of the domain server, over Neo4j.

Each method runs one read transaction (guards.TIMEOUT seconds at most, guards.MAX_ROWS rows at most for any query)
and returns an `Evidence` item without an evidence ID: the ledger is the client's. Every tool takes `as_of`: facts
dated after it are ignored, and saved analytics (risk assessments, communities, look-alikes) are read at the latest
date saved on or before it, with `values.as_of` saying which. When none is saved, the result says `found: false` and
lists the dates that are. The queries return named properties only, never a whole node, and none of them reads PHMSA's
own significance flag, which is an answer key: "significant" is always the project's rule.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from typing import Any

from neo4j import unit_of_work

from phmsa_kg import config
from phmsa_kg.analytics.graph import AS_OF_LATEST
from phmsa_kg.analytics.rates import MATERIAL_CAVEAT
from phmsa_kg.analytics.units import ENFORCEMENT_YEARS, FIRST_YEAR, _years_before, report_year
from phmsa_kg.ids import operator_iri, section_iri
from phmsa_kg.mcp_server import guards
from phmsa_kg.mcp_server.cypher import checked_cypher, keyed, plain
from phmsa_kg.mcp_server.evidence import Evidence, evidence

TEXT_CHARS = 2000
CITED_SECTIONS = 20  # as many sections as an item can name in its sources
COMMUNITY_MEMBERS_SHOWN = 10  # as many of a community's members as an item names
SOURCE_ROWS = 10  # the incidents, and the mileage records, a rate or count names as its sources
CANDIDATES = 10  # as many operators as find_operator returns
ALLEGED = "alleged"  # a citation in an enforcement case is an allegation, never a finding
DECADE_CAVEAT = ("The installation year is that of the item involved, often a valve, fitting or other equipment, "
                 "while the miles are pipe only, so a newer decade's rate is not the rate of the pipe laid then.")
NO_PLASTIC = "the hazardous liquid form has no plastic value, so there are no incidents to set against its miles"
NO_MILES = "the annual reports give no miles for it"
FACTOR_PROPERTIES = {"shrunk_sig_rate": "sig_rate", "enforcement_rate": "enforcement_rate"}  # a factor's saved value

BUILD = "MATCH (b:Build {project: 'phmsa-kg'}) RETURN b.id AS id"

RANK = """
MATCH (a:RiskAssessment {state: $state, system: $system}) WHERE a.as_of <= $as_of
WITH max(a.as_of) AS as_of
MATCH (a:RiskAssessment {state: $state, system: $system, as_of: as_of})-[:ASSESSES]->(o:Operator)
RETURN a.iri AS iri, toString(a.as_of) AS as_of, a.model_version AS model_version, a.rank AS rank,
       o.operator_id AS operator_id, o.name AS operator, o.iri AS operator_iri, a.score AS score,
       a.top_factors AS top_factors, a.miles AS miles, a.sig_count AS sig_count, a.sig_rate AS sig_rate,
       a.enforcement_rate AS enforcement_rate
ORDER BY a.rank LIMIT $k
"""

RANK_DATES = """
MATCH (a:RiskAssessment {state: $state, system: $system})
RETURN DISTINCT toString(a.as_of) AS as_of ORDER BY as_of LIMIT $rows
"""

UNIT = """
MATCH (a:RiskAssessment {state: $state, system: $system, operator_id: $operator_id}) WHERE a.as_of <= $as_of
WITH max(a.as_of) AS as_of
MATCH (a:RiskAssessment {state: $state, system: $system, operator_id: $operator_id, as_of: as_of})-[:ASSESSES]->(o:Operator)
RETURN a.iri AS iri, toString(a.as_of) AS as_of, a.model_version AS model_version, a.rank AS rank,
       o.name AS operator, o.iri AS operator_iri, a.score AS score, a.top_factors AS top_factors, a.miles AS miles,
       a.sig_count AS sig_count, a.sig_rate AS sig_rate, a.enforcement_rate AS enforcement_rate
"""

PROFILE_COUNTS = """
MATCH (o:Operator {iri: $operator})
OPTIONAL MATCH (o)<-[:REPORTED_BY]-(i:Incident)
  WHERE i.state = $state AND i.system = $system AND i.date >= $since AND i.date <= $as_of
RETURN o.name AS operator, count(i) AS incidents, count(CASE WHEN i.line_pipe THEN 1 END) AS line_pipe,
       count(CASE WHEN i.significant THEN 1 END) AS significant,
       count(CASE WHEN i.significant AND i.line_pipe THEN 1 END) AS significant_line_pipe
"""

PROFILE_CAUSES = """
MATCH (:Operator {iri: $operator})<-[:REPORTED_BY]-(i:Incident)-[:HAS_CAUSE]->(c:Cause)
WHERE i.state = $state AND i.system = $system AND i.date >= $since AND i.date <= $as_of
OPTIONAL MATCH (c)-[:BROADER]->(parent:Cause)
WITH coalesce(parent, c) AS category, count(i) AS incidents
RETURN category.iri AS iri, category.label AS category, incidents
ORDER BY incidents DESC, category LIMIT 5
"""

PROFILE_SIGNIFICANT = """
MATCH (:Operator {iri: $operator})<-[:REPORTED_BY]-(i:Incident)-[:HAS_CAUSE]->(c:Cause)
WHERE i.significant AND i.state = $state AND i.system = $system AND i.date >= $since AND i.date <= $as_of
OPTIONAL MATCH (c)-[:BROADER]->(parent:Cause)
WITH i, coalesce(parent, c) AS category
RETURN i.iri AS iri, toString(i.date) AS date, category.label AS cause, i.cost_1984 AS cost_1984
ORDER BY i.date DESC, i.iri LIMIT 5
"""

# The significant incidents behind a saved score: line-pipe incidents tied to the unit's mileage records, which is the
# population `unit_features` counts (a significant incident that is not line pipe is not part of the score).
UNIT_SIGNIFICANT = """
MATCH (:Operator {iri: $operator})<-[:FOR_OPERATOR]-(:Mileage {state: $state, system: $system})
      <-[:IN_UNIT]-(i:Incident)-[:HAS_CAUSE]->(c:Cause)
WHERE i.line_pipe AND i.significant AND i.date >= $since AND i.date <= $as_of
OPTIONAL MATCH (c)-[:BROADER]->(parent:Cause)
WITH i, coalesce(parent, c) AS category
RETURN i.iri AS iri, toString(i.date) AS date, category.label AS cause, i.cost_1984 AS cost_1984
ORDER BY i.date DESC, i.iri LIMIT 5
"""

PROFILE_MILEAGE = """
MATCH (m:Mileage)-[:FOR_OPERATOR]->(:Operator {iri: $operator})
WHERE m.state = $state AND (m.system = $system OR m.system STARTS WITH $system + '-') AND m.year <= $mileage_year
RETURN m.iri AS iri, m.year AS year, m.onshore_miles AS onshore_miles
ORDER BY m.year DESC, m.iri LIMIT $rows
"""

CASES_BY_TYPE = """
MATCH (o:Operator {iri: $operator})
OPTIONAL MATCH (o)<-[:AGAINST]-(c:EnforcementCase) WHERE c.opened >= $since AND c.opened <= $as_of
RETURN o.name AS operator, c.case_type AS case_type, count(c) AS cases, sum(c.proposed_penalty) AS proposed,
       sum(c.assessed_penalty) AS assessed
ORDER BY cases DESC, case_type LIMIT $rows
"""

MOST_CITED = """
MATCH (:Operator {iri: $operator})<-[:AGAINST]-(c:EnforcementCase)-[:ALLEGES]->(v:AllegedViolation)-[:CITES]->(s:Section)
WHERE c.opened >= $since AND c.opened <= $as_of
RETURN s.iri AS iri, s.number AS number, s.title AS title, count(DISTINCT v) AS citations
ORDER BY citations DESC, number LIMIT 5
"""

LATEST_CASES = """
MATCH (:Operator {iri: $operator})<-[:AGAINST]-(c:EnforcementCase) WHERE c.opened >= $since AND c.opened <= $as_of
RETURN c.iri AS iri ORDER BY c.opened DESC, c.iri LIMIT 10
"""

CAUSES = """
MATCH (cause:Cause) WHERE toUpper(cause.label) = toUpper($label)
OPTIONAL MATCH (cause)-[:BROADER]->(parent:Cause)
WITH cause, parent WHERE $parent IS NULL OR toUpper(parent.label) = toUpper($parent)
RETURN cause.iri AS iri, cause.label AS label, parent.label AS parent
ORDER BY parent, iri
"""

CITED = """
MATCH (:Cause {iri: $cause})<-[:BROADER*0..]-(:Cause)<-[:HAS_CAUSE]-(i:Incident)<-[:NAMES]-(c:EnforcementCase)
WHERE ($system IS NULL OR i.system = $system) AND i.date <= $as_of AND c.opened <= $as_of
WITH DISTINCT c
MATCH (c)-[:ALLEGES]->(v:AllegedViolation)-[:CITES]->(s:Section)
OPTIONAL MATCH (o:FinalOrder {iri: v.outcome_source}) WHERE v.order_outcome IS NOT NULL AND o.date <= $as_of
WITH s, v, o
RETURN s.iri AS iri, s.number AS number, s.title AS title, count(DISTINCT v) AS citations,
       [d IN collect(DISTINCT CASE WHEN o IS NULL THEN null
                     ELSE {outcome: v.order_outcome, source: o.iri, violation: v.iri} END)
        WHERE d IS NOT NULL] AS decided
ORDER BY citations DESC, number LIMIT $rows
"""

ASSESSMENTS = """
MATCH (a:RiskAssessment {state: $state, system: $system}) RETURN count(a) AS assessments
"""

SECTION = """
MATCH (s:Section {iri: $iri})
RETURN s.iri AS iri, s.number AS number, s.title AS title, s.subpart_title AS subpart_title,
       substring(s.text, 0, $chars) AS text
"""

# The communities and look-alikes that `communities --save` and `lookalikes --save` keep in Neo4j, at the latest date
# saved on or before `as_of`. A community has no number of its own: it is the last part of its IRI.
COMMUNITY = """
MATCH (c:Community {system: $system}) WHERE c.as_of <= $as_of
WITH max(c.as_of) AS as_of
MATCH (:Operator {iri: $operator})-[:IN_COMMUNITY]->(c:Community {system: $system, as_of: as_of})
RETURN c.iri AS iri, toString(c.as_of) AS as_of, c.size AS size, c.top_causes AS top_causes,
       c.top_shares AS top_shares
ORDER BY c.iri LIMIT 1
"""

# The latest date a set is saved on or before `as_of` (null when none is), and the operator's name (null when there is
# no such operator): what "in no community at that date" says.
COMMUNITY_LATEST = """
MATCH (c:Community {system: $system}) WHERE c.as_of <= $as_of
WITH max(c.as_of) AS as_of
OPTIONAL MATCH (o:Operator {iri: $operator})
RETURN toString(as_of) AS as_of, o.name AS operator
"""

COMMUNITY_MEMBERS = """
MATCH (m:Operator)-[:IN_COMMUNITY]->(:Community {iri: $community})
RETURN m.iri AS iri, m.name AS name
ORDER BY name, iri LIMIT $rows
"""

COMMUNITY_DATES = """
MATCH (c:Community {system: $system})
RETURN DISTINCT toString(c.as_of) AS as_of ORDER BY as_of LIMIT $rows
"""

COMMUNITIES = """
MATCH (c:Community {system: $system}) WHERE c.as_of <= $as_of
WITH max(c.as_of) AS latest
MATCH (c:Community {system: $system, as_of: latest})
OPTIONAL MATCH (m:Operator)-[:IN_COMMUNITY]->(c)
WITH c, m ORDER BY m.name, m.iri
WITH c, collect(CASE WHEN m IS NULL THEN null  // collect skips a null, not a map of nulls: a memberless community
                ELSE {iri: m.iri, operator_id: m.operator_id, name: m.name} END)[0..$members] AS members
RETURN c.iri AS iri, toString(c.as_of) AS as_of, c.size AS size, c.top_causes AS top_causes,
       c.top_shares AS top_shares, members
ORDER BY size DESC, iri LIMIT $rows
"""

LOOKALIKES = """
MATCH (:Operator {iri: $operator})-[saved:SIMILAR_TO]->(:Operator) WHERE saved.as_of <= $as_of
WITH max(saved.as_of) AS as_of
MATCH (:Operator {iri: $operator})-[r:SIMILAR_TO {as_of: as_of}]->(b:Operator)
RETURN b.iri AS iri, toString(r.as_of) AS as_of, b.operator_id AS operator_id, b.name AS name, r.score AS similarity
ORDER BY r.rank, b.operator_id LIMIT $k
"""

LOOKALIKE_DATES = """
MATCH ()-[r:SIMILAR_TO]->()
RETURN DISTINCT toString(r.as_of) AS as_of ORDER BY as_of LIMIT $rows
"""

# The incidents CQ4 counts, by the same window and filters as queries/cq4*.cypher: the sources of a rate or a count.
_CAUSE_FILTER = """($cause IS NULL OR EXISTS {
      MATCH (i)-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(k:Cause)
      WHERE NOT (k)-[:BROADER]->() AND toUpper(k.label) = toUpper($cause)
    })"""
_INCIDENTS = f"""
MATCH (i:Incident {{system: $system, line_pipe: true}})
WHERE $first_year <= i.date.year <= $last_year AND i.date <= $as_of AND ($state IS NULL OR i.state = $state)
  AND {_CAUSE_FILTER} AND %s
"""
_NEWEST = "RETURN i.iri AS iri ORDER BY i.date DESC, i.iri LIMIT $rows"
RATE_INCIDENTS = _INCIDENTS % "i.installation_year IS NOT NULL" + _NEWEST
MATERIAL_INCIDENTS = _INCIDENTS % "true" + _NEWEST
MILEAGE_SOURCES = """
MATCH (m:Mileage {system: $system})
WHERE $first_year <= m.year <= $last_year AND ($state IS NULL OR m.state = $state)
RETURN m.iri AS iri ORDER BY m.year DESC, m.iri LIMIT $rows
"""
MATERIAL_MILEAGE_SOURCES = """
MATCH (m:MaterialMileage {system: $system})
WHERE $first_year <= m.year <= $last_year
RETURN m.iri AS iri ORDER BY m.year DESC, m.iri LIMIT $rows
"""

# Counts of the line-pipe incidents by what fills a field, and how many incidents fill it at all. %s is the test that
# an incident fills the field, with `i` the incident.
FILLED = {"manufacturer": "EXISTS { (i)-[:MANUFACTURED_BY]->(:Manufacturer) }",
          "cause": "EXISTS { (i)-[:HAS_CAUSE]->(:Cause) }", "material": "i.material IS NOT NULL"}
_COUNTED = """
MATCH (i:Incident {system: $system, line_pipe: true})
WHERE $first_year <= i.date.year <= $last_year AND i.date <= $as_of AND ($state IS NULL OR i.state = $state)
"""
COVERAGE = _COUNTED + "RETURN count(i) AS total, count(CASE WHEN %s THEN 1 END) AS filled"
COUNTED_SOURCES = _COUNTED + "  AND %s\n" + _NEWEST
COUNT_CAUSE = _COUNTED + """
MATCH (i)-[:HAS_CAUSE]->(c:Cause)
OPTIONAL MATCH (c)-[:BROADER]->(parent:Cause)
WITH i, coalesce(parent, c) AS category
RETURN category.label AS value, count(DISTINCT i) AS incidents ORDER BY incidents DESC, value
"""
COUNT_MATERIAL = _COUNTED + """  AND i.material IS NOT NULL
RETURN i.material AS value, count(i) AS incidents ORDER BY incidents DESC, value
"""

def _plain(text: str) -> str:
    """Cypher for `text` lower-cased with . - ' , removed and & read as ` and `: the same as `words_of` does."""
    expression = f"toLower({text})"
    for mark in (".", "-", "'", ","):
        expression = f"replace({expression}, \"{mark}\", '')"
    return f"replace({expression}, '&', ' and ')"


# Every word of the question must be a whole word of the name or of an alias (as `words_of` splits them), so the LIMIT
# only ever cuts true matches, never hides one behind names that merely contain a word.
FIND_OPERATOR = f"""
MATCH (o:Operator)
WHERE ALL(word IN $words WHERE {_plain("o.name")} =~ ('.*(^|[^a-z0-9])' + word + '([^a-z0-9]|$).*')
          OR any(alias IN coalesce(o.aliases, []) WHERE
                 {_plain("alias")} =~ ('.*(^|[^a-z0-9])' + word + '([^a-z0-9]|$).*')))
RETURN o.iri AS iri, o.operator_id AS operator_id, o.name AS name, coalesce(o.aliases, []) AS aliases
ORDER BY CASE WHEN {_plain("o.name")} = $phrase THEN 0
              WHEN any(alias IN coalesce(o.aliases, []) WHERE {_plain("alias")} = $phrase) THEN 1 ELSE 2 END,
         size(o.name), o.operator_id LIMIT $rows
"""


@cache
def query_file(name: str) -> str:
    return (config.QUERIES_DIR / name).read_text()


def whole_percent(share: float) -> int:
    """A share as a whole percent, rounded half up as the citation check rounds, so that "38%" has a value to match."""
    return int((Decimal(str(share)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def words_of(text: str) -> list[str]:
    """The lower-case words of a name, ignoring punctuation: "Acme Pipeline, Inc." gives acme, pipeline, inc. A . - ' or ,
    is dropped without a break ("A.B.C." is abc, "Mid-America" is midamerica); "&" is the word "and" ("A&B" is
    a, and, b, the same as "A and B"); any other mark splits."""
    return re.findall(r"[a-z0-9]+", re.sub(r"[.'\-,]", "", text.lower()).replace("&", " and "))


def mileage_year(as_of: date, system: str) -> int:
    """The last annual report year already filed on `as_of` for a system: the same `report_year` the ranking uses
    (gas reports are due March 15 and hazardous liquid reports June 15 of the next year), at most 2025."""
    return report_year(system, as_of)


def order_outcomes(decided: list[dict]) -> list[dict]:
    """What final orders decided for a section's alleged violations (the maintainer's hand labels), counted by outcome,
    each with the orders that decided it. The citations stay alleged; an outcome is shown with its source."""
    found: dict[str, dict[str, set]] = {}
    for d in decided:
        entry = found.setdefault(d["outcome"], {"violations": set(), "sources": set()})
        entry["violations"].add(d["violation"])
        entry["sources"].add(d["source"])
    return [{"outcome": outcome, "violations": len(entry["violations"]), "sources": sorted(entry["sources"])}
            for outcome, entry in sorted(found.items())]


class GraphTools:
    def __init__(self, driver, rules=None, embedder=None):
        self.driver = driver
        self.rules = rules  # for the rule tools of part 2
        self.embedder = embedder  # for the narrative search tool of part 2

    def _read(self, work) -> tuple[Any, str]:
        """Run `work(tx)` as one read transaction that the server stops after TIMEOUT seconds. Returns what it
        returned and the ID of the build the database holds, read in the same transaction."""
        def read(tx):
            result = work(tx)
            builds = tx.run(BUILD).data()
            return result, str(builds[0]["id"]) if builds else "unknown"

        with self.driver.session(max_transaction_retry_time=guards.RETRY_TIME) as session:
            return session.execute_read(unit_of_work(timeout=guards.TIMEOUT)(read))

    def assessment_count(self, state: str, system: str) -> int:
        """How many risk assessments are saved for a state and system. Not a tool: it is no evidence."""
        state, system = state.upper(), system.lower()

        def work(tx):
            return tx.run(ASSESSMENTS, state=state, system=system).data()[0]["assessments"]

        return int(self._read(work)[0])

    def rank_operators(self, state: str, system: str, k: int = 10, as_of: date = AS_OF_LATEST) -> Evidence:
        """The top k units in a state and system by the latest risk assessments saved on or before `as_of`."""
        state, system, k = state.upper(), system.lower(), max(1, min(k, guards.MAX_ROWS))
        arguments = {"state": state, "system": system, "k": k, "as_of": as_of.isoformat()}

        def work(tx):
            rows = tx.run(RANK, state=state, system=system, k=k, as_of=as_of).data()
            dates = [] if rows else tx.run(RANK_DATES, state=state, system=system, as_of=as_of,
                                           rows=guards.MAX_ROWS).data()
            return rows, dates

        (rows, dates), build = self._read(work)
        if not rows:
            values = {"found": False, "state": state, "system": system, "saved_dates": [d["as_of"] for d in dates]}
            return evidence("rank_operators", arguments, values, [], build)
        units = [{key: row[key] for key in ("rank", "operator_id", "operator", "operator_iri", "score", "miles",
                                            "sig_count", "sig_rate", "enforcement_rate", "top_factors")}
                 for row in rows]
        values = {"found": True, "state": state, "system": system, "as_of": rows[0]["as_of"],
                  "model_version": rows[0]["model_version"], "units": units}
        return evidence("rank_operators", arguments, values, [row["iri"] for row in rows], build)

    def explain_score(self, operator_id: int, state: str, system: str, as_of: date = AS_OF_LATEST) -> Evidence:
        """The top factors of one unit's saved score (an operator in a state and system), each with its feature
        value where one is saved, and the facts behind them, from the population the score used: its significant line-pipe
        incidents in the unit, and its enforcement cases opened in the five years up to the score's date (after the
        date five years earlier, up to and including it)."""
        state, system, operator = state.upper(), system.lower(), operator_iri(operator_id)
        arguments = {"operator_id": operator_id, "state": state, "system": system, "as_of": as_of.isoformat()}

        def work(tx):
            unit = tx.run(UNIT, operator_id=operator_id, state=state, system=system, as_of=as_of).data()
            if not unit:
                dates = tx.run(RANK_DATES, state=state, system=system, rows=guards.MAX_ROWS).data()
                return unit, dates, [], [], []
            scored = date.fromisoformat(unit[0]["as_of"])  # the facts the score was made from
            params = {"operator": operator, "state": state, "system": system, "since": date(FIRST_YEAR, 1, 1),
                      "as_of": scored}
            # the score's window is (five years before, scored]: the queries' `since` is inclusive, so the next day
            cases = {"operator": operator, "as_of": scored,
                     "since": _years_before(scored, ENFORCEMENT_YEARS) + timedelta(days=1)}
            return (unit, [], tx.run(UNIT_SIGNIFICANT, **params).data(), tx.run(MOST_CITED, **cases).data(),
                    tx.run(LATEST_CASES, **cases).data())

        (unit, dates, significant, cited, latest), build = self._read(work)
        if not unit:
            values = {"found": False, "operator_id": operator_id, "state": state, "system": system,
                      "saved_dates": [d["as_of"] for d in dates]}
            return evidence("explain_score", arguments, values, [], build)
        found = unit[0]
        factors = [{"factor": name, "measure": FACTOR_PROPERTIES.get(name),
                    "value": found[FACTOR_PROPERTIES[name]] if name in FACTOR_PROPERTIES else None}
                   for name in found["top_factors"] or []]
        values = {"found": True, "operator_id": operator_id, "operator": found["operator"], "state": state,
                  "system": system, "as_of": found["as_of"], "model_version": found["model_version"],
                  "rank": found["rank"], "score": found["score"], "miles": found["miles"],
                  "significant_incidents_count": found["sig_count"], "factors": factors,
                  "latest_significant": [{key: row[key] for key in ("iri", "date", "cause", "cost_1984")}
                                         for row in significant],
                  "most_cited_sections": [{"number": row["number"], "title": row["title"],
                                           "citations": row["citations"], "status": ALLEGED} for row in cited]}
        sources = [found["iri"], found["operator_iri"]] + [row["iri"] for row in significant]
        sources += [row["iri"] for row in latest]
        return evidence("explain_score", arguments, values, sources, build)

    def incident_rates(self, dimension: str, system: str, state: str | None = None, cause: str | None = None,
                       as_of: date = AS_OF_LATEST) -> Evidence:
        """Line-pipe incidents per 1,000 mile-years by installation decade (per state or national) or by material
        (national), from the report years already due on `as_of`, with the records behind the numbers."""
        system, state = system.lower(), state.upper() if state else None
        if dimension not in ("decade", "material"):
            raise ValueError("dimension is decade or material")
        if dimension == "material" and state:
            raise ValueError("Material rates are national: the annual reports give material miles with no state.")
        first, last = FIRST_YEAR, mileage_year(as_of, system)
        arguments = {"dimension": dimension, "system": system, "state": state, "cause": cause,
                     "as_of": as_of.isoformat()}
        params = {"system": system, "state": state, "cause": cause, "as_of": as_of, "first_year": first,
                  "last_year": last}
        decade = dimension == "decade"

        def work(tx):
            cq4 = query_file("cq4.cypher" if decade else "cq4-material.cypher")
            rows = tx.run(cq4, **params).data()
            incidents = tx.run(RATE_INCIDENTS if decade else MATERIAL_INCIDENTS, **params,
                               rows=SOURCE_ROWS).data()
            miles = tx.run(MILEAGE_SOURCES if decade else MATERIAL_MILEAGE_SOURCES, **params,
                           rows=SOURCE_ROWS).data()
            return rows, incidents, miles

        (rows, incidents, miles), build = self._read(work)
        key = "decade" if decade else "material"
        shown = [{key: row[key], "incidents": row["incidents"], "mile_years": row["mile_years"],
                  **self._rate(row, system, key)} for row in rows]
        values = {"dimension": dimension, "system": system, "state": state, "cause": cause,
                  "first_year": first, "last_year": last, "per": "1,000 mile-years", "rows": shown,
                  "caveat": DECADE_CAVEAT if decade else MATERIAL_CAVEAT}
        sources = [row["iri"] for row in incidents] + [row["iri"] for row in miles]
        return evidence("incident_rates", arguments, values, sources, build)

    @staticmethod
    def _rate(row: dict, system: str, key: str) -> dict:
        """A row's rate, or None and why the form can't support one."""
        if key == "material" and row["material"] == "plastic" and system == "hl":
            return {"rate": None, "rate_note": NO_PLASTIC}
        if row["rate"] is None:
            return {"rate": None, "rate_note": NO_MILES if row["mile_years"] == 0 else "no rate"}
        return {"rate": row["rate"], "rate_note": None}

    def incident_counts(self, field: str, system: str, state: str | None = None,
                        as_of: date = AS_OF_LATEST) -> Evidence:
        """Counts and shares of the line-pipe incidents by manufacturer, cause category or material, and how many
        incidents fill the field at all."""
        system, state = system.lower(), state.upper() if state else None
        if field not in FILLED:
            raise ValueError("field is manufacturer, cause or material")
        first, last = FIRST_YEAR, as_of.year
        arguments = {"field": field, "system": system, "state": state, "as_of": as_of.isoformat()}
        params = {"system": system, "state": state, "as_of": as_of, "first_year": first, "last_year": last}

        def work(tx):
            coverage = (tx.run(COVERAGE % FILLED[field], **params).data() or [{"total": 0, "filled": 0}])[0]
            if field == "manufacturer":
                counted = tx.run(query_file("cq4-manufacturer.cypher"), **params).data()
                counted = [{"value": row["manufacturer"], "incidents": row["incidents"], "share": row["share"]}
                           for row in counted]
            else:
                counted = tx.run(COUNT_CAUSE if field == "cause" else COUNT_MATERIAL, **params).data()
            sources = tx.run(COUNTED_SOURCES % FILLED[field], **params, rows=SOURCE_ROWS).data()
            return coverage, counted, sources

        (coverage, counted, found), build = self._read(work)
        filled = coverage["filled"]
        rows = [{"value": row["value"], "incidents": row["incidents"],
                 "share": row.get("share", row["incidents"] / filled if filled else None)}
                for row in counted[:guards.MAX_ROWS]]
        values = {"field": field, "system": system, "state": state, "population": "line-pipe incidents",
                  "first_year": first, "last_year": last, "total_incidents": coverage["total"], "filled": filled,
                  "filled_share": filled / coverage["total"] if coverage["total"] else None,
                  "groups": len(counted), "rows": rows}
        return evidence("incident_counts", arguments, values, [row["iri"] for row in found], build)

    def operator_communities(self, system: str, as_of: date = AS_OF_LATEST) -> Evidence:
        """The saved communities of operators with similar failure causes for a system (hl or gt), the latest set
        saved on or before `as_of`: each with its size, top causes and up to 10 member operators."""
        system = system.lower()
        arguments = {"system": system, "as_of": as_of.isoformat()}

        def work(tx):
            rows = tx.run(COMMUNITIES, system=system, as_of=as_of, members=COMMUNITY_MEMBERS_SHOWN,
                          rows=guards.MAX_ROWS).data()
            dates = [] if rows else tx.run(COMMUNITY_DATES, system=system, rows=guards.MAX_ROWS).data()
            return rows, dates

        (rows, dates), build = self._read(work)
        if not rows:
            values = {"found": False, "system": system, "saved_dates": [d["as_of"] for d in dates]}
            return evidence("operator_communities", arguments, values, [], build)
        communities = [{"community": int(row["iri"].rsplit("/", 1)[1]), "size": row["size"],
                        "top_causes": [{"cause": cause, "share": share}
                                       for cause, share in zip(row["top_causes"], row["top_shares"])],
                        "members": [{"operator_id": m["operator_id"], "name": m["name"]} for m in row["members"]]}
                       for row in rows]
        values = {"found": True, "system": system, "as_of": rows[0]["as_of"], "communities": communities}
        sources = [row["iri"] for row in rows] + [m["iri"] for row in rows for m in row["members"]]
        return evidence("operator_communities", arguments, values, sources, build)

    def operator_community(self, operator_id: int, system: str, as_of: date = AS_OF_LATEST) -> Evidence:
        """The saved community an operator is in for a system (hl or gt), as of the latest date saved on or before
        `as_of`: its number and size, its top causes with their shares (and the shares as whole percents) of its
        members' incidents, and up to 10 of its members' names. An operator left out of the latest saved set gets
        `found: false` with `in_community: false`, the set's date and its name; with no set saved on or before `as_of`
        it gets `found: false` and the saved dates."""
        system, operator = system.lower(), operator_iri(operator_id)
        arguments = {"operator_id": operator_id, "system": system, "as_of": as_of.isoformat()}

        def work(tx):
            found = tx.run(COMMUNITY, operator=operator, system=system, as_of=as_of).data()
            members = (tx.run(COMMUNITY_MEMBERS, community=found[0]["iri"], rows=COMMUNITY_MEMBERS_SHOWN).data()
                       if found else [])
            latest = [] if found else tx.run(COMMUNITY_LATEST, operator=operator, system=system, as_of=as_of).data()
            saved = bool(latest and latest[0]["as_of"])
            dates = [] if found or saved else tx.run(COMMUNITY_DATES, system=system, rows=guards.MAX_ROWS).data()
            return found, members, dates, latest[0] if saved else None

        (found, members, dates, latest), build = self._read(work)
        if not found and latest:  # communities are saved: this operator is in none of the latest set
            values = {"found": False, "in_community": False, "operator_id": operator_id,
                      "operator": latest["operator"], "system": system, "as_of": latest["as_of"],
                      "note": f"the operator is in no community in the set saved at {latest['as_of']}, the latest "
                              f"on or before the date asked"}
            return evidence("operator_community", arguments, values, [operator] if latest["operator"] else [], build)
        if not found:
            values = {"found": False, "saved_dates": [d["as_of"] for d in dates]}
            return evidence("operator_community", arguments, values, [], build)
        community = found[0]
        values = {"found": True, "operator_id": operator_id, "system": system, "as_of": community["as_of"],
                  "community": int(community["iri"].rsplit("/", 1)[1]), "size": community["size"],
                  "top_causes": [{"cause": cause, "share": share, "share_percent": whole_percent(share)}
                                 for cause, share in zip(community["top_causes"], community["top_shares"])],
                  "members": [row["name"] for row in members]}
        return evidence("operator_community", arguments, values, [community["iri"]] + [row["iri"] for row in members],
                        build)

    def similar_operators(self, operator_id: int, k: int = 5, as_of: date = AS_OF_LATEST) -> Evidence:
        """The k operators most like this one by their saved look-alikes, as of the latest date saved on or before
        `as_of`: the most similar first, each with its operator id, name and similarity (cosine, -1 to 1)."""
        operator, k = operator_iri(operator_id), max(1, min(k, guards.MAX_ROWS))
        arguments = {"operator_id": operator_id, "k": k, "as_of": as_of.isoformat()}

        def work(tx):
            rows = tx.run(LOOKALIKES, operator=operator, k=k, as_of=as_of).data()
            dates = [] if rows else tx.run(LOOKALIKE_DATES, rows=guards.MAX_ROWS).data()
            return rows, dates

        (rows, dates), build = self._read(work)
        if not rows:
            values = {"found": False, "saved_dates": [d["as_of"] for d in dates]}
            return evidence("similar_operators", arguments, values, [], build)
        values = {"found": True, "operator_id": operator_id, "as_of": rows[0]["as_of"],
                  "similar": [{"rank": rank, "operator_id": row["operator_id"], "name": row["name"],
                               "similarity": row["similarity"]} for rank, row in enumerate(rows, start=1)]}
        return evidence("similar_operators", arguments, values, [operator] + [row["iri"] for row in rows], build)

    def cited_sections(self, cause_category: str, system: str | None = None, as_of: date = AS_OF_LATEST) -> Evidence:
        """CQ3 for any cause, a top-level category or a sub-cause: the sections cited most often, as alleged
        violations, in enforcement cases opened on or before `as_of` that name incidents of that cause (or its
        sub-causes), in one system or, when `system` is None, in all of them, each case counted once. A sub-cause
        name that occurs under two categories is written "NAME (under CATEGORY)"; a bare one comes back
        `ambiguous`, listing the ways to write it, and an unknown one with `found` false."""
        system = system.lower() if system else None
        arguments = {"cause_category": cause_category, "system": system, "as_of": as_of.isoformat()}
        qualified = re.fullmatch(r"\s*(.+?)\s*\(\s*under\s+(.+?)\s*\)\s*", cause_category, re.IGNORECASE)
        label, parent = qualified.groups() if qualified else (cause_category.strip(), None)

        def work(tx):
            causes = tx.run(CAUSES, label=label, parent=parent).data()
            if len(causes) != 1:
                return causes, []
            return causes, tx.run(CITED, cause=causes[0]["iri"], system=system, as_of=as_of, rows=CITED_SECTIONS).data()

        (causes, rows), build = self._read(work)
        values: dict = {"cause_category": cause_category, "system": system or "all", "found": bool(causes)}
        if len(causes) > 1:
            values["ambiguous"] = [f"{c['label']} (under {c['parent']})" if c["parent"] else c["label"] for c in causes]
        elif causes:
            values["cause"] = causes[0]["label"] + (f" (under {causes[0]['parent']})" if causes[0]["parent"] else "")
        values |= {"sections": [{"number": row["number"], "title": row["title"], "citations": row["citations"],
                                "status": ALLEGED, "order_outcomes": order_outcomes(row.get("decided") or [])}
                               for row in rows]}
        orders = sorted({source for row in rows for d in row.get("decided") or [] for source in [d["source"]]})
        return evidence("cited_sections", arguments, values, [row["iri"] for row in rows] + orders, build)

    def operator_profile(self, operator_id: int, state: str, system: str, as_of: date = AS_OF_LATEST) -> Evidence:
        """An operator's incidents in a state and system from 2010 to `as_of`: counts, the top 5 cause categories,
        the 5 latest significant incidents and the latest report year's onshore miles (the newest already due on `as_of`)."""
        state, system, operator = state.upper(), system.lower(), operator_iri(operator_id)
        arguments = {"operator_id": operator_id, "state": state, "system": system, "as_of": as_of.isoformat()}
        params = {"operator": operator, "state": state, "system": system, "since": date(FIRST_YEAR, 1, 1),
                  "as_of": as_of}

        def work(tx):
            counts = tx.run(PROFILE_COUNTS, **params).data()
            return (counts, tx.run(PROFILE_CAUSES, **params).data(), tx.run(PROFILE_SIGNIFICANT, **params).data(),
                    tx.run(PROFILE_MILEAGE, **params, mileage_year=mileage_year(as_of, system), rows=guards.MAX_ROWS).data())

        (counts, causes, significant, mileage), build = self._read(work)
        found = counts[0] if counts else None
        latest = [row for row in mileage if row["year"] == mileage[0]["year"]]
        values = {
            "operator_id": operator_id, "operator": found and found["operator"], "state": state, "system": system,
            "since_year": FIRST_YEAR, "as_of": as_of.isoformat(),
            "incidents": found["incidents"] if found else 0,
            "line_pipe_incidents": found["line_pipe"] if found else 0,
            "other_incidents": found["incidents"] - found["line_pipe"] if found else 0,
            "significant_incidents": found["significant"] if found else 0,
            "significant_line_pipe_incidents": found["significant_line_pipe"] if found else 0,
            "top_causes": [{"category": row["category"], "incidents": row["incidents"]} for row in causes],
            "latest_significant": [{key: row[key] for key in ("iri", "date", "cause", "cost_1984")}
                                   for row in significant],
            "latest_mileage": ({"year": latest[0]["year"],
                                "onshore_miles": round(sum(row["onshore_miles"] for row in latest), 3)}
                               if latest else None)}
        sources = [operator] if found else []
        sources += [row["iri"] for row in significant] + [row["iri"] for row in causes]
        sources += [row["iri"] for row in latest]
        return evidence("operator_profile", arguments, values, sources, build)

    def enforcement_history(self, operator_id: int, since_year: int = 2016, as_of: date = AS_OF_LATEST) -> Evidence:
        """An operator's enforcement cases opened from a year to `as_of`: counts by type, the penalty totals and the
        5 most-cited sections. Every citation is alleged, not proven."""
        operator = operator_iri(operator_id)
        arguments = {"operator_id": operator_id, "since_year": since_year, "as_of": as_of.isoformat()}
        params = {"operator": operator, "since": date(since_year, 1, 1), "as_of": as_of}

        def work(tx):
            return (tx.run(CASES_BY_TYPE, **params, rows=guards.MAX_ROWS).data(),
                    tx.run(MOST_CITED, **params).data(), tx.run(LATEST_CASES, **params).data())

        (by_type, sections, latest), build = self._read(work)
        name = by_type[0]["operator"] if by_type else None  # an operator with no case in the window has one null row
        by_type = [row for row in by_type if row["cases"]]
        values = {
            "operator_id": operator_id, "operator": name,
            "since_year": since_year, "cases": sum(row["cases"] for row in by_type),
            "cases_by_type": {row["case_type"]: row["cases"] for row in by_type},
            "proposed_penalty_total": round(sum((row["proposed"] or 0.0 for row in by_type), 0.0), 2),
            "assessed_penalty_total": round(sum((row["assessed"] or 0.0 for row in by_type), 0.0), 2),
            "most_cited_sections": [{"number": row["number"], "title": row["title"], "citations": row["citations"],
                                     "status": ALLEGED} for row in sections]}
        sources = [operator] if name else []
        sources += [row["iri"] for row in sections] + [row["iri"] for row in latest]
        return evidence("enforcement_history", arguments, values, sources, build)

    def find_operator(self, name: str, as_of: date = AS_OF_LATEST) -> Evidence:
        """Operators whose name or alias matches a company named in a question, ignoring case and punctuation: the
        whole name first, then an alias, then all the words. Up to 10 candidates with their IDs and how each matched.
        It never picks one when several match: the caller chooses."""
        arguments = {"name": name, "as_of": as_of.isoformat()}
        words = words_of(name)

        def work(tx):
            if not words:
                return []
            return tx.run(FIND_OPERATOR, words=words, phrase=" ".join(words), rows=guards.MAX_ROWS).data()

        rows, build = self._read(work)
        truncated = len(rows) >= guards.MAX_ROWS  # the database may hold more matches than were read
        candidates = []
        for row in rows:
            if words_of(row["name"]) == words:
                how = 0, "name"
            elif any(words_of(alias) == words for alias in row["aliases"]):
                how = 1, "alias"
            elif all(word in words_of(row["name"]) or any(word in words_of(alias) for alias in row["aliases"])
                     for word in words):
                how = 2, "words"
            else:
                continue
            candidates.append((how[0], row["operator_id"], {"operator_id": row["operator_id"], "iri": row["iri"],
                                                            "name": row["name"], "matched": how[1]}))
        found = [candidate for _, _, candidate in sorted(candidates, key=lambda c: c[:2])][:CANDIDATES]
        values = {"found": bool(found), "candidates": found, "ambiguous": len(found) > 1 or truncated}
        if truncated:
            values["truncated"] = True
        return evidence("find_operator", arguments, values, [candidate["iri"] for candidate in found], build)

    def section_text(self, section: str) -> Evidence:
        """A rule section's number, title, subpart title and the first 2,000 characters of its text. The single
        agent's tool until the rule tools of part 2."""
        number = section.split("(")[0].strip()  # 195.452(b) is cited as part of section 195.452

        def work(tx):
            return tx.run(SECTION, iri=section_iri(number), chars=TEXT_CHARS).data()

        rows, build = self._read(work)
        if not rows:  # the number asked for stays in the arguments: the values must not name a section that isn't there
            return evidence("section_text", {"section": number}, {"found": False}, [], build)
        found = rows[0]
        values = {"found": True, "number": found["number"], "title": found["title"],
                  "subpart_title": found["subpart_title"], "text": found["text"]}
        return evidence("section_text", {"section": number}, values, [found["iri"]], build)

    def cypher(self, query: str) -> Evidence:
        """A free-form read: `query` runs as written in one read transaction once `checked_cypher` passes it, and at
        most MAX_ROWS rows come back (`truncated` says when there were more). A source is one of the project's IRIs
        held under a key named `iri` or ending in `_iri` (a node's own, or a column so named), so a string the query
        makes up under another name is no source."""
        checked = checked_cypher(query)  # before any session: a refused query never reaches the database

        def work(tx):
            return [record.data() for record in tx.run(checked).fetch(guards.MAX_ROWS + 1)]

        rows, build = self._read(work)
        kept = [plain(row) for row in rows[:guards.MAX_ROWS]]
        sources = [value for key, value in keyed(kept)
                   if (key == "iri" or key.endswith("_iri")) and isinstance(value, str) and value.startswith(config.ID)]
        values = {"rows": kept, "truncated": len(rows) > guards.MAX_ROWS}
        return evidence("cypher", {"query": query}, values, sources, build)
