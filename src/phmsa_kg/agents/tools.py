"""Read-only tools over the Neo4j graph for an agent to call.

Each method runs one read transaction (10 seconds at most, 50 rows at most for any query), records what it found in the
evidence ledger and returns the ledger item as a dict, so nothing reaches a model that the ledger doesn't hold. The
queries return named properties only, never a whole node, and none of them reads PHMSA's own significance flag, which
is an answer key: "significant" is always the project's rule.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from neo4j import unit_of_work

from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.analytics.units import FIRST_YEAR
from phmsa_kg.ids import operator_iri, section_iri

TIMEOUT = 10  # seconds a read transaction may run
MAX_ROWS = 50
MAX_SOURCES = 20
TEXT_CHARS = 2000
CITED_SECTIONS = 20  # as many sections as an item can name in its sources
COMMUNITY_MEMBERS_SHOWN = 10  # as many of a community's members as an item names
ALLEGED = "alleged"  # a citation in an enforcement case is an allegation, never a finding

RANK = """
MATCH (a:RiskAssessment {state: $state, system: $system})
WITH max(a.as_of) AS as_of
MATCH (a:RiskAssessment {state: $state, system: $system, as_of: as_of})-[:ASSESSES]->(o:Operator)
RETURN a.iri AS iri, toString(a.as_of) AS as_of, a.model_version AS model_version, a.rank AS rank,
       o.operator_id AS operator_id, o.name AS operator, o.iri AS operator_iri, a.score AS score,
       a.top_factors AS top_factors, a.miles AS miles, a.sig_count AS sig_count, a.sig_rate AS sig_rate,
       a.enforcement_rate AS enforcement_rate
ORDER BY a.rank LIMIT $k
"""

PROFILE_COUNTS = """
MATCH (o:Operator {iri: $operator})
OPTIONAL MATCH (o)<-[:REPORTED_BY]-(i:Incident) WHERE i.state = $state AND i.system = $system AND i.date >= $since
RETURN o.name AS operator, count(i) AS incidents, count(CASE WHEN i.line_pipe THEN 1 END) AS line_pipe,
       count(CASE WHEN i.significant THEN 1 END) AS significant,
       count(CASE WHEN i.significant AND i.line_pipe THEN 1 END) AS significant_line_pipe
"""

PROFILE_CAUSES = """
MATCH (:Operator {iri: $operator})<-[:REPORTED_BY]-(i:Incident)-[:HAS_CAUSE]->(c:Cause)
WHERE i.state = $state AND i.system = $system AND i.date >= $since
OPTIONAL MATCH (c)-[:BROADER]->(parent:Cause)
WITH coalesce(parent, c) AS category, count(i) AS incidents
RETURN category.iri AS iri, category.label AS category, incidents
ORDER BY incidents DESC, category LIMIT 5
"""

PROFILE_SIGNIFICANT = """
MATCH (:Operator {iri: $operator})<-[:REPORTED_BY]-(i:Incident)-[:HAS_CAUSE]->(c:Cause)
WHERE i.significant AND i.state = $state AND i.system = $system AND i.date >= $since
OPTIONAL MATCH (c)-[:BROADER]->(parent:Cause)
WITH i, coalesce(parent, c) AS category
RETURN i.iri AS iri, toString(i.date) AS date, category.label AS cause, i.cost_1984 AS cost_1984
ORDER BY i.date DESC, i.iri LIMIT 5
"""

PROFILE_MILEAGE = """
MATCH (m:Mileage)-[:FOR_OPERATOR]->(:Operator {iri: $operator})
WHERE m.state = $state AND (m.system = $system OR m.system STARTS WITH $system + '-')
RETURN m.iri AS iri, m.year AS year, m.onshore_miles AS onshore_miles
ORDER BY m.year DESC, m.iri LIMIT $rows
"""

CASES_BY_TYPE = """
MATCH (o:Operator {iri: $operator})
OPTIONAL MATCH (o)<-[:AGAINST]-(c:EnforcementCase) WHERE c.opened >= $since
RETURN o.name AS operator, c.case_type AS case_type, count(c) AS cases, sum(c.proposed_penalty) AS proposed,
       sum(c.assessed_penalty) AS assessed
ORDER BY cases DESC, case_type LIMIT $rows
"""

MOST_CITED = """
MATCH (:Operator {iri: $operator})<-[:AGAINST]-(c:EnforcementCase)-[:ALLEGES]->(v:AllegedViolation)-[:CITES]->(s:Section)
WHERE c.opened >= $since
RETURN s.iri AS iri, s.number AS number, s.title AS title, count(DISTINCT v) AS citations
ORDER BY citations DESC, number LIMIT 5
"""

LATEST_CASES = """
MATCH (:Operator {iri: $operator})<-[:AGAINST]-(c:EnforcementCase) WHERE c.opened >= $since
RETURN c.iri AS iri ORDER BY c.opened DESC, c.iri LIMIT 10
"""

CITED = """
MATCH (category:Cause) WHERE NOT (category)-[:BROADER]->() AND toUpper(category.label) = toUpper($category)
MATCH (category)<-[:BROADER*0..]-(:Cause)<-[:HAS_CAUSE]-(:Incident {system: $system})<-[:NAMES]-(c:EnforcementCase)
WITH DISTINCT c
MATCH (c)-[:ALLEGES]->(v:AllegedViolation)-[:CITES]->(s:Section)
RETURN s.iri AS iri, s.number AS number, s.title AS title, count(DISTINCT v) AS citations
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

# The communities and look-alikes that `communities --save` and `lookalikes --save` keep in Neo4j, as of the latest date
# saved. A community has no number of its own: it is the last part of its IRI.
COMMUNITY = """
MATCH (c:Community {system: $system})
WITH max(c.as_of) AS as_of
MATCH (:Operator {iri: $operator})-[:IN_COMMUNITY]->(c:Community {system: $system, as_of: as_of})
RETURN c.iri AS iri, toString(c.as_of) AS as_of, c.size AS size, c.top_causes AS top_causes,
       c.top_shares AS top_shares
ORDER BY c.iri LIMIT 1
"""

COMMUNITY_MEMBERS = """
MATCH (m:Operator)-[:IN_COMMUNITY]->(:Community {iri: $community})
RETURN m.iri AS iri, m.name AS name
ORDER BY name, iri LIMIT $rows
"""

LOOKALIKES = """
MATCH (:Operator)-[saved:SIMILAR_TO]->(:Operator)
WITH max(saved.as_of) AS as_of
MATCH (:Operator {iri: $operator})-[r:SIMILAR_TO {as_of: as_of}]->(b:Operator)
RETURN b.iri AS iri, toString(r.as_of) AS as_of, b.operator_id AS operator_id, b.name AS name, r.score AS similarity
ORDER BY r.rank, b.operator_id LIMIT $k
"""


def whole_percent(share: float) -> int:
    """A share as a whole percent, rounded half up as the citation check rounds, so that "38%" has a value to match."""
    return int((Decimal(str(share)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


class DomainTools:
    def __init__(self, driver, ledger: EvidenceLedger):
        self.driver = driver
        self.ledger = ledger

    def _read(self, work):
        """Run `work(tx)` as one read transaction that the server stops after TIMEOUT seconds."""
        with self.driver.session() as session:
            return session.execute_read(unit_of_work(timeout=TIMEOUT)(work))

    def _record(self, tool: str, arguments: dict[str, Any], values: dict[str, Any], sources: list[str]) -> dict:
        unique = list(dict.fromkeys(sources))[:MAX_SOURCES]
        return self.ledger.record(tool, arguments, values, unique).model_dump()

    def assessment_count(self, state: str, system: str) -> int:
        """How many risk assessments are saved for a state and system. Not a tool: it leaves nothing in the ledger."""
        state, system = state.upper(), system.lower()

        def work(tx):
            return tx.run(ASSESSMENTS, state=state, system=system).single()["assessments"]

        return int(self._read(work))

    def rank_operators(self, state: str, system: str, k: int = 10) -> dict:
        """The top k operators in a state and system by the latest saved risk assessments (hl or gt)."""
        state, system, k = state.upper(), system.lower(), max(1, min(k, MAX_ROWS))

        def work(tx):
            return tx.run(RANK, state=state, system=system, k=k).data()

        rows = self._read(work)
        units = [{key: row[key] for key in ("rank", "operator_id", "operator", "operator_iri", "score", "miles",
                                            "sig_count", "sig_rate", "enforcement_rate", "top_factors")}
                 for row in rows]
        values = {"state": state, "system": system, "as_of": rows[0]["as_of"] if rows else None,
                  "model_version": rows[0]["model_version"] if rows else None, "units": units}
        return self._record("rank_operators", {"state": state, "system": system, "k": k}, values,
                            [row["iri"] for row in rows])

    def operator_profile(self, operator_id: int, state: str, system: str) -> dict:
        """An operator's incidents in a state and system since 2010: counts, the top 5 cause categories, the 5 latest
        significant incidents and the latest year's onshore miles."""
        state, system, operator = state.upper(), system.lower(), operator_iri(operator_id)
        params = {"operator": operator, "state": state, "system": system, "since": date(FIRST_YEAR, 1, 1)}

        def work(tx):
            counts = tx.run(PROFILE_COUNTS, params).data()
            return (counts, tx.run(PROFILE_CAUSES, params).data(), tx.run(PROFILE_SIGNIFICANT, params).data(),
                    tx.run(PROFILE_MILEAGE, params, rows=MAX_ROWS).data())

        counts, causes, significant, mileage = self._read(work)
        found = counts[0] if counts else None
        latest = [row for row in mileage if row["year"] == mileage[0]["year"]]
        values = {
            "operator_id": operator_id, "operator": found and found["operator"], "state": state, "system": system,
            "since_year": FIRST_YEAR,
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
        return self._record("operator_profile", {"operator_id": operator_id, "state": state, "system": system},
                            values, sources)

    def enforcement_history(self, operator_id: int, since_year: int = 2016) -> dict:
        """An operator's enforcement cases opened since a year: counts by type, the penalty totals and the 5
        most-cited sections. Every citation is alleged, not proven."""
        operator = operator_iri(operator_id)
        params = {"operator": operator, "since": date(since_year, 1, 1)}

        def work(tx):
            return (tx.run(CASES_BY_TYPE, params, rows=MAX_ROWS).data(), tx.run(MOST_CITED, params).data(),
                    tx.run(LATEST_CASES, params).data())

        by_type, sections, latest = self._read(work)
        by_type = [row for row in by_type if row["cases"]]
        values = {
            "operator_id": operator_id, "operator": by_type[0]["operator"] if by_type else None,
            "since_year": since_year, "cases": sum(row["cases"] for row in by_type),
            "cases_by_type": {row["case_type"]: row["cases"] for row in by_type},
            "proposed_penalty_total": round(sum((row["proposed"] or 0.0 for row in by_type), 0.0), 2),
            "assessed_penalty_total": round(sum((row["assessed"] or 0.0 for row in by_type), 0.0), 2),
            "most_cited_sections": [{"number": row["number"], "title": row["title"], "citations": row["citations"],
                                     "status": ALLEGED} for row in sections]}
        sources = [operator] if by_type else []
        sources += [row["iri"] for row in sections] + [row["iri"] for row in latest]
        return self._record("enforcement_history", {"operator_id": operator_id, "since_year": since_year}, values,
                            sources)

    def cited_sections(self, cause_category: str, system: str) -> dict:
        """CQ3 for any cause category: the sections cited most often, as alleged violations, in enforcement cases that
        name incidents of that category (or its sub-causes) in a system."""
        system = system.lower()

        def work(tx):
            return tx.run(CITED, category=cause_category, system=system, rows=CITED_SECTIONS).data()

        rows = self._read(work)
        values = {"cause_category": cause_category, "system": system,
                  "sections": [{"number": row["number"], "title": row["title"], "citations": row["citations"],
                                "status": ALLEGED} for row in rows]}
        return self._record("cited_sections", {"cause_category": cause_category, "system": system}, values,
                            [row["iri"] for row in rows])

    def section_text(self, section: str) -> dict:
        """A rule section's number, title, subpart title and the first 2,000 characters of its text."""
        number = section.split("(")[0].strip()  # 195.452(b) is cited as part of section 195.452

        def work(tx):
            return tx.run(SECTION, iri=section_iri(number), chars=TEXT_CHARS).data()

        rows = self._read(work)
        if not rows:  # the number asked for stays in the arguments: the values must not name a section that isn't there
            return self._record("section_text", {"section": number}, {"found": False}, [])
        found = rows[0]
        values = {"found": True, "number": found["number"], "title": found["title"],
                  "subpart_title": found["subpart_title"], "text": found["text"]}
        return self._record("section_text", {"section": number}, values, [found["iri"]])

    def operator_community(self, operator_id: int, system: str) -> dict:
        """The saved community an operator is in for a system (hl or gt), as of the latest date saved: its number and
        size, its top causes with their shares (and the shares as whole percents) of its members' incidents, and up to
        10 of its members' names."""
        system, operator = system.lower(), operator_iri(operator_id)
        arguments = {"operator_id": operator_id, "system": system}

        def work(tx):
            found = tx.run(COMMUNITY, operator=operator, system=system).data()
            members = (tx.run(COMMUNITY_MEMBERS, community=found[0]["iri"], rows=COMMUNITY_MEMBERS_SHOWN).data()
                       if found else [])
            return found, members

        found, members = self._read(work)
        if not found:
            return self._record("operator_community", arguments, {"found": False}, [])
        community = found[0]
        values = {"found": True, "operator_id": operator_id, "system": system, "as_of": community["as_of"],
                  "community": int(community["iri"].rsplit("/", 1)[1]), "size": community["size"],
                  "top_causes": [{"cause": cause, "share": share, "share_percent": whole_percent(share)}
                                 for cause, share in zip(community["top_causes"], community["top_shares"])],
                  "members": [row["name"] for row in members]}
        return self._record("operator_community", arguments, values,
                            [community["iri"]] + [row["iri"] for row in members])

    def similar_operators(self, operator_id: int, k: int = 5) -> dict:
        """The k operators most like this one by their saved look-alikes, as of the latest date saved: the most similar
        first, each with its operator id, name and similarity (cosine, from -1 to 1)."""
        operator, k = operator_iri(operator_id), max(1, min(k, MAX_ROWS))
        arguments = {"operator_id": operator_id, "k": k}

        def work(tx):
            return tx.run(LOOKALIKES, operator=operator, k=k).data()

        rows = self._read(work)
        if not rows:
            return self._record("similar_operators", arguments, {"found": False}, [])
        values = {"found": True, "operator_id": operator_id, "as_of": rows[0]["as_of"],
                  "similar": [{"rank": rank, "operator_id": row["operator_id"], "name": row["name"],
                               "similarity": row["similarity"]} for rank, row in enumerate(rows, start=1)]}
        return self._record("similar_operators", arguments, values, [operator] + [row["iri"] for row in rows])
