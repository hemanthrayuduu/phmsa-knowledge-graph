"""Graph analytics in Neo4j's Graph Data Science library: communities of operators with similar failure causes (CQ5),
the most central rule sections, ranked by PageRank over their cross-references, and the operators that most resemble
one another, or the operators that later received large penalties (CQ6).

Every call is repeatable: each algorithm runs with `concurrency: 1`, projections are built in sorted order, and every
result is sorted with explicit tie-breaks. Every projection is dropped when its call ends, whatever happens.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any, Literal, NamedTuple

MIN_INCIDENTS = 5  # an operator with fewer incidents has no failure-cause profile worth comparing
MIN_CASES = 3  # nor has one with fewer cases a violation profile, unless it has the incidents
PENALTY_PERCENTILE = 0.9  # a penalty is large when it is among the largest tenth of those assessed so far
SEED = 42  # the `randomSeed` for the algorithms that take one; node similarity and Louvain take none
AS_OF_LATEST = date(2026, 8, 31)  # the date of the last incident
AS_OF_PENALTIES = date(2021, 12, 31)  # the large-penalty check profiles companies as of then; later penalties are "later"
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
# The operators with MIN_INCIDENTS incidents or MIN_CASES cases up to `as_of` (an operator that has neither a cause nor
# a violation category to its name isn't projected). Each is linked to the cause categories of its incidents, weighted
# by their share of its incidents, and to the violation categories of its alleged violations, weighted by their share of
# the alleged violations in its cases. The links are undirected, so the embeddings spread from operator to operator
# through the categories they share.
PROJECT_EMBEDDINGS = """
MATCH (o:Operator)
OPTIONAL MATCH (i:Incident)-[:REPORTED_BY]->(o) WHERE i.date <= $as_of
WITH o, count(i) AS incident_count
OPTIONAL MATCH (c:EnforcementCase)-[:AGAINST]->(o) WHERE c.opened <= $as_of
WITH o, incident_count, count(c) AS case_count
WHERE incident_count >= $min_incidents OR case_count >= $min_cases
CALL (o, incident_count) {
  MATCH (i:Incident)-[:REPORTED_BY]->(o) WHERE i.date <= $as_of
  MATCH (i)-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(target:Cause) WHERE NOT (target)-[:BROADER]->()
  WITH target, count(i) AS n
  RETURN target, 'CAUSED_BY' AS kind, toFloat(n) / incident_count AS weight
  UNION
  MATCH (c:EnforcementCase)-[:AGAINST]->(o) WHERE c.opened <= $as_of
  MATCH (c)-[:ALLEGES]->(v:AllegedViolation)
  WITH collect(v) AS violations
  UNWIND violations AS v
  MATCH (v)-[:IN_CATEGORY]->(target:ViolationCategory)
  WITH target, size(violations) AS total, count(v) AS n
  RETURN target, 'CITED_FOR' AS kind, toFloat(n) / total AS weight
}
WITH o, target, kind, weight ORDER BY o.operator_id, kind, target.label
WITH gds.graph.project($name, o, target, {sourceNodeLabels: labels(o), targetNodeLabels: labels(target),
                                          relationshipType: kind, relationshipProperties: {weight: weight}},
                       {undirectedRelationshipTypes: ['*']}) AS g
RETURN g.graphName AS name
"""
EMBED = ("CALL gds.fastRP.mutate($name, {embeddingDimension: 64, iterationWeights: [0.0, 1.0, 1.0], "
         "relationshipWeightProperty: 'weight', mutateProperty: 'embedding', randomSeed: $seed, concurrency: 1})")
EMBEDDED = """
CALL gds.graph.nodeProperty.stream($name, 'embedding', ['Operator']) YIELD nodeId
WITH gds.util.asNode(nodeId) AS o
RETURN o.operator_id AS operator_id, o.name AS name
"""
NEIGHBOURS = """
CALL gds.knn.stream($name, {nodeLabels: ['Operator'], nodeProperties: {embedding: 'COSINE'}, topK: $top_k,
                            randomSeed: $seed, sampleRate: 1.0, deltaThreshold: 0.0, concurrency: 1})
YIELD node1, node2, similarity
RETURN gds.util.asNode(node1).operator_id AS operator_id, gds.util.asNode(node2).operator_id AS neighbour, similarity
"""
LARGE_PENALTY = """
MATCH (c:EnforcementCase) WHERE c.opened <= $as_of AND c.assessed_penalty > 0
RETURN percentileDisc(c.assessed_penalty, $percentile) AS threshold
"""
LATER_PENALTIES = """
MATCH (c:EnforcementCase)-[:AGAINST]->(o:Operator) WHERE c.opened > $as_of AND o.operator_id IN $operators
WITH o, max(c.assessed_penalty) AS largest WHERE largest IS NOT NULL
RETURN o.operator_id AS operator_id, largest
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


class Embedding(NamedTuple):
    """The in-memory graph in which the operators are embedded, and the operators in it: their IDs and names."""

    graph: str
    operators: dict[int, str]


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


@contextmanager
def embed_operators(driver, as_of: date) -> Iterator[Embedding]:
    """Embed the operators with FastRP, over an undirected graph of the cause categories of their incidents and the
    violation categories of their alleged violations, up to `as_of`. Operators with similar profiles, or whose
    profiles share categories with the same other operators, get similar embeddings. The graph is dropped when the
    block ends. No operator is embedded when there is nothing to profile."""
    with projection(driver, "lookalikes") as name:
        operators: dict[int, str] = {}
        with driver.session() as session:
            if _project(session, PROJECT_EMBEDDINGS, name, as_of=as_of, min_incidents=MIN_INCIDENTS,
                        min_cases=MIN_CASES):
                session.run(EMBED, name=name, seed=SEED).consume()
                operators = {row["operator_id"]: row["name"] for row in session.run(EMBEDDED, name=name)}
        yield Embedding(name, dict(sorted(operators.items())))


def _neighbours(driver, embedding: Embedding, top_k: int) -> dict[int, list[dict]]:
    """For each embedded operator, the `top_k` operators with the most similar embeddings (kNN over cosine similarity,
    from 0 to 1), the most similar first, then the lowest ID."""
    top_k = min(top_k, len(embedding.operators) - 1)
    found: dict[int, list[dict]] = {operator_id: [] for operator_id in embedding.operators}
    if top_k < 1:
        return found
    with driver.session() as session:
        for row in session.run(NEIGHBOURS, name=embedding.graph, top_k=top_k, seed=SEED):
            found[row["operator_id"]].append({
                "operator_id": row["neighbour"], "name": embedding.operators[row["neighbour"]],
                "similarity": row["similarity"]})
    for neighbours in found.values():
        neighbours.sort(key=lambda neighbour: (-neighbour["similarity"], neighbour["operator_id"]))
    return found


def similarities(driver, as_of: date = AS_OF_LATEST, k: int = 5) -> dict[int, list[dict]]:
    """The `k` operators most like each operator that has a profile up to `as_of`: at least MIN_INCIDENTS incidents or
    MIN_CASES cases, and a cause or violation category among them."""
    with embed_operators(driver, as_of) as embedding:
        return _neighbours(driver, embedding, k)


def similar_operators(driver, operator_id: int, k: int = 5, as_of: date = AS_OF_LATEST) -> list[dict]:
    """The `k` operators most like this one, as `{operator_id, name, similarity}`: the most similar first, then the
    lowest ID. An operator with no profile has none."""
    return similarities(driver, as_of, k).get(operator_id, [])


def penalty_lookalikes(driver, as_of: date = AS_OF_PENALTIES, k: int = 5) -> dict:
    """Which operators look like those that later received large penalties, and were they penalized too?

    A penalty is large if it reaches the PENALTY_PERCENTILE of the penalties above 0 assessed in cases opened up to
    `as_of`. The targets are the profiled operators with a case opened after `as_of` whose assessed penalty is large.
    Each target is listed with its `k` most similar profiled operators that are not targets. `hit_rate` is the share
    of those look-alikes (each counted once) assessed a penalty above 0 in a case opened after `as_of`, and
    `base_rate` the same share of every profiled operator that is not a target. The profiles use only what is dated
    up to `as_of`.
    """
    with embed_operators(driver, as_of) as embedding, driver.session() as session:
        threshold = session.run(LARGE_PENALTY, as_of=as_of, percentile=PENALTY_PERCENTILE).single()["threshold"]
        later = {row["operator_id"]: row["largest"] for row in session.run(
            LATER_PENALTIES, as_of=as_of, operators=list(embedding.operators))}
        targets = [] if threshold is None else [operator_id for operator_id, largest in later.items()
                                               if largest >= threshold]
        neighbours = _neighbours(driver, embedding, k + len(targets))  # enough that k of them aren't targets
    listed = {operator_id: [n for n in neighbours[operator_id] if n["operator_id"] not in targets][:k]
              for operator_id in sorted(targets)}
    penalized = {operator_id for operator_id, largest in later.items() if largest > 0}
    lookalikes = {n["operator_id"] for found in listed.values() for n in found}
    others = set(embedding.operators) - set(targets)
    return {"as_of": as_of, "threshold": threshold,
            "targets": [{"operator_id": operator_id, "name": embedding.operators[operator_id], "lookalikes": found}
                        for operator_id, found in listed.items()],
            "hit_rate": len(lookalikes & penalized) / len(lookalikes) if lookalikes else None,
            "base_rate": len(others & penalized) / len(others) if others else None,
            "embedded": len(embedding.operators)}
