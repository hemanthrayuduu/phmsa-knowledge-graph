"""Graph analytics in Neo4j's Graph Data Science library: communities of operators with similar failure causes (CQ5),
and the most central rule sections, ranked by PageRank over their cross-references.

Every call is repeatable: each algorithm runs with `concurrency: 1`, projections are built in sorted order, and every
result is sorted with explicit tie-breaks. Every projection is dropped when its call ends, whatever happens.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any, Literal

MIN_INCIDENTS = 5  # an operator with fewer incidents has no failure-cause profile worth comparing
SEED = 42  # the `randomSeed` for the algorithms that take one; node similarity and Louvain take none
AS_OF_LATEST = date(2026, 8, 31)  # the date of the last incident
INCORPORATION_SECTIONS = ("192.7", "195.3")  # "documents incorporated by reference": nearly every section refers to them
LEADERS = 5  # members named for each community: the ones with the most incidents
TOP_CAUSES = 3

# Each operator with MIN_INCIDENTS incidents of the system up to `as_of`, and the cause categories (the top of the
# BROADER hierarchy) of those incidents: `n` incidents of each, out of the operator's `total`.
PROFILES = """
MATCH (i:Incident {system: $system})-[:REPORTED_BY]->(o:Operator)
WHERE i.date <= $as_of
WITH o, collect(i) AS incidents
WHERE size(incidents) >= $min_incidents
UNWIND incidents AS i
MATCH (i)-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(category:Cause) WHERE NOT (category)-[:BROADER]->()
WITH o, size(incidents) AS total, category, count(i) AS n
"""
PROJECT_PROFILES = PROFILES + """
ORDER BY o.operator_id, category.label
WITH gds.graph.project($name, o, category, {sourceNodeLabels: ['Operator'], targetNodeLabels: ['Cause'],
                                            relationshipProperties: {weight: toFloat(n) / total}}) AS g
RETURN g.graphName AS name
"""
READ_PROFILES = PROFILES + """
RETURN o.operator_id AS operator_id, o.name AS name, total, category.label AS cause, n
"""
# Node similarity says "A is like B" in one direction or both. Louvain works best on undirected relationships (the GDS
# manual projects them so), so the two directions become one, with the larger score.
SIMILARITY = ("CALL gds.nodeSimilarity.mutate($name, {topK: 10, similarityCutoff: 0.5, "
              "relationshipWeightProperty: 'weight', mutateRelationshipType: 'SIMILAR', mutateProperty: 'score', "
              "concurrency: 1})")
UNDIRECTED = ("CALL gds.graph.relationships.toUndirected($name, {relationshipType: 'SIMILAR', "
              "mutateRelationshipType: 'SIMILAR_UNDIRECTED', aggregation: {score: 'MAX'}, concurrency: 1})")
LOUVAIN = """
CALL gds.louvain.stream($name, {nodeLabels: ['Operator'], relationshipTypes: ['SIMILAR_UNDIRECTED'],
                                relationshipWeightProperty: 'score', concurrency: 1})
YIELD nodeId, communityId
RETURN gds.util.asNode(nodeId).operator_id AS operator_id, communityId
"""
PROJECT_RULES = """
MATCH (s:Section) WHERE NOT s.number IN $left_out
OPTIONAL MATCH (s)-[:REFERS_TO]->(t:Section) WHERE NOT t.number IN $left_out
WITH s, t ORDER BY s.number, t.number
WITH gds.graph.project($name, s, t) AS g
RETURN g.graphName AS name
"""
RANK_RULES = """
CALL gds.pageRank.stream($name, {dampingFactor: 0.85, concurrency: 1}) YIELD nodeId, score
WITH gds.util.asNode(nodeId) AS s, score
WHERE $part IS NULL OR s.part = $part
WITH s, score ORDER BY score DESC, s.number LIMIT $k
OPTIONAL MATCH (v:AllegedViolation)-[:CITES]->(s)
RETURN s.number AS number, s.title AS title, score, count(DISTINCT v) AS citations
ORDER BY score DESC, number
"""
LEFT_OUT = """
UNWIND $numbers AS number
MATCH (s:Section {number: number})
OPTIONAL MATCH (r:Section)-[:REFERS_TO]->(s)
RETURN s.number AS number, count(DISTINCT r) AS referenced_by
ORDER BY number
"""


class Communities(list[dict]):
    """The communities of two or more operators. `profiled` operators were compared, and `unclustered` of them are
    in no community. An operator with too few incidents was never profiled, so it is in neither count."""

    def __init__(self, communities: list[dict] | None = None, profiled: int = 0) -> None:
        super().__init__(communities or [])
        self.profiled = profiled
        self.unclustered = profiled - sum(c["size"] for c in self)


@contextmanager
def projection(driver, purpose: str) -> Iterator[str]:
    """A fresh name for an in-memory GDS graph. The graph is dropped when the block ends, if it was ever made."""
    name = f"phmsa-{purpose}-{uuid.uuid4().hex[:8]}"
    try:
        yield name
    finally:
        with driver.session() as session:
            session.run("CALL gds.graph.drop($name, false) YIELD graphName", name=name).consume()  # not the old `schema`


def _project(session, query: str, name: str, **parameters: Any) -> bool:
    """Run a projecting query. It makes no graph when there is nothing to project."""
    record = session.run(query, name=name, **parameters).single()
    return record is not None and record["name"] is not None


def operator_communities(driver, system: Literal["hl", "gt"], as_of: date = AS_OF_LATEST) -> Communities:
    """Group the operators whose incidents up to `as_of` have similar causes.

    An operator is profiled by the share of its incidents in each cause category. Operators whose profiles are
    similar (weighted Jaccard of at least 0.5, each one's 10 nearest) are joined, and Louvain finds the communities
    in that network. Only communities of 2 or more operators are returned, numbered from 1 by size (largest first),
    then by smallest operator ID.
    """
    parameters = {"system": system, "as_of": as_of, "min_incidents": MIN_INCIDENTS}
    with projection(driver, "causes") as name, driver.session() as session:
        if not _project(session, PROJECT_PROFILES, name, **parameters):
            return Communities()
        session.run(SIMILARITY, name=name).consume()
        session.run(UNDIRECTED, name=name).consume()
        assignments = [(row["operator_id"], row["communityId"]) for row in session.run(LOUVAIN, name=name)]
        profiles = [row.data() for row in session.run(READ_PROFILES, **parameters)]
    groups: dict[int, list[int]] = {}
    for operator_id, community_id in assignments:
        groups.setdefault(community_id, []).append(operator_id)
    members_of = sorted((sorted(members) for members in groups.values() if len(members) >= 2),
                        key=lambda members: (-len(members), members[0]))
    totals = {row["operator_id"]: row["total"] for row in profiles}
    names = {row["operator_id"]: row["name"] for row in profiles}
    causes: dict[int, Counter[str]] = {operator_id: Counter() for operator_id in totals}
    for row in profiles:
        causes[row["operator_id"]][row["cause"]] += row["n"]
    communities = []
    for number, members in enumerate(members_of, start=1):
        pooled: Counter[str] = Counter()
        for operator_id in members:
            pooled.update(causes[operator_id])
        incidents = sum(totals[operator_id] for operator_id in members)
        top = sorted(pooled.items(), key=lambda item: (-item[1], item[0]))[:TOP_CAUSES]
        leaders = sorted(members, key=lambda operator_id: (-totals[operator_id], operator_id))[:LEADERS]
        communities.append({
            "community": number, "size": len(members), "members": members,
            "top_causes": [{"cause": cause, "share": count / incidents} for cause, count in top],
            "leaders": [{"operator_id": operator_id, "name": names[operator_id], "incidents": totals[operator_id]}
                        for operator_id in leaders]})
    return Communities(communities, profiled=len(assignments))


def central_rules(driver, part: int | None = None, k: int = 10) -> dict:
    """The `k` most central sections (of one part, if given) by PageRank over REFERS_TO, with the number of alleged
    violations that cite each. §192.7 and §195.3 incorporate documents by reference and nearly every section refers
    to them, so they would crowd out the rest: they are left out of the graph and named in `left_out`, with the number
    of sections that refer to each."""
    left_out = list(INCORPORATION_SECTIONS)
    with projection(driver, "rules") as name, driver.session() as session:
        if not _project(session, PROJECT_RULES, name, left_out=left_out):
            return {"rules": [], "left_out": []}
        rules = [row.data() for row in session.run(RANK_RULES, name=name, part=part, k=k)]
        omitted = [row.data() for row in session.run(LEFT_OUT, numbers=left_out)]
    return {"rules": rules, "left_out": omitted}
