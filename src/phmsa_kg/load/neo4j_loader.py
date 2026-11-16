"""The same facts as a property graph: nodes keyed by IRI, loaded into Neo4j with MERGE so reloading is safe."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from datetime import date

import numpy as np

from phmsa_kg.facts.chunks import Chunk
from phmsa_kg.facts.models import FactSet
from phmsa_kg.ids import community_iri, operator_iri
from phmsa_kg.ingest.mileage import BUCKET_NAMES, MATERIAL_NAMES

BATCH = 1000
PROJECT = "phmsa-kg"
EXTRA_LABELS = {"Build", "Investigation", "RiskAssessment", "Community"}  # the build marker, and what is saved later
VECTOR_INDEXES = {"narrative_chunks": "NarrativeChunk", "rule_chunks": "RuleChunk"}  # index name: label it covers


class ForeignDatabase(Exception):
    """The database holds data this project didn't create, so a full rebuild must not clear it."""


def clear_database(driver, mapping: dict) -> None:
    """Empty the database for a full rebuild, but only if every node in it carries one of this project's labels."""
    ours = set(mapping["labels"].values()) | EXTRA_LABELS
    with driver.session() as session:
        present = {r["label"] for r in session.run("MATCH (n) UNWIND labels(n) AS label RETURN DISTINCT label")}
        unlabelled = session.run("MATCH (n) WHERE size(labels(n)) = 0 RETURN count(n) AS c").single()["c"]
        foreign = sorted(present - ours)
        if foreign or unlabelled:
            what = ", ".join(foreign) if foreign else "nodes without labels"
            raise ForeignDatabase(f"Neo4j holds data this project didn't create ({what}), so it wasn't cleared")
        # In batches, so a full graph goes in many small transactions, not one that has to fit in memory.
        # Saved investigations are kept: they're work the build can't recreate.
        session.run("MATCH (n) WHERE NOT n:Investigation CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS"
                    ).consume()


RELINK_ABOUT = """
MATCH (i:Investigation) WHERE i.operators IS NOT NULL
UNWIND i.operators AS iri
MATCH (o:Operator {iri: iri})
MERGE (i)-[:ABOUT]->(o)
"""

# A source can carry any label, so this runs once per label in the database (each has an IRI index); an unlabelled
# MATCH would scan every node.
RELINK_CITES = """
MATCH (i:Investigation) WHERE i.sources IS NOT NULL
UNWIND i.sources AS iri
WITH collect(DISTINCT iri) AS wanted
MATCH (s:`{label}`) WHERE s.iri IN wanted
MATCH (i:Investigation) WHERE s.iri IN i.sources
MERGE (i)-[:CITES]->(s)
"""


def relink_investigations(driver) -> int:
    """Make each saved investigation's ABOUT and CITES links again from the IRIs it stores: a rebuild deletes every
    node they pointed at. Linking twice makes no second link. Returns how many investigations there are."""
    with driver.session() as session:
        session.run(RELINK_ABOUT).consume()
        for label in session.run("CALL db.labels() YIELD label RETURN label").value():
            if label != "Investigation":
                session.run(RELINK_CITES.format(label=label.replace("`", "``"))).consume()
        return session.run("MATCH (i:Investigation) RETURN count(i) AS n").single()["n"]


def mark_build(driver, build_id: str) -> None:
    """Record which build the database holds."""
    with driver.session() as session:
        session.run("MERGE (b:Build {project: $project}) SET b.id = $id, b.loaded_at = datetime()",
                    project=PROJECT, id=build_id).consume()


def _snake(name: str) -> str:
    """`Pre1940` becomes `pre_1940`, `UnknownDecade` becomes `unknown_decade`, `SteelCpBare` becomes `steel_cp_bare`,
    `1940s` stays."""
    return re.sub(r"(?<=[a-z])(?=[A-Z0-9])", "_", name).lower()


def to_rows(facts: FactSet, significance: dict[str, list[str]], mapping: dict, chunks: Sequence[Chunk] = (),
            vectors: np.ndarray | None = None) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """Nodes by label and relationships by type, named through the ontology's Neo4j mapping. Each node's `source` is
    the named graph its facts are in. `chunks` become NarrativeChunk and RuleChunk nodes, each carrying its vector
    from the matching row of `vectors` when there is one."""
    label, rel = mapping["labels"], mapping["relationships"]
    sections = {s.iri for s in facts.sections}
    section_iri = {s.number: s.iri for s in facts.sections}
    nodes: dict[str, list[dict]] = {name: [] for name in label.values()}
    rels: dict[str, list[dict]] = {name: [] for name in rel.values()}

    def link(kind: str, start: str, end: str) -> None:
        rels[rel[kind]].append({"from": start, "to": end})

    for op in facts.operators:
        nodes[label["operator"]].append({"iri": op.iri, "operator_id": op.operator_id, "name": op.name,
                                         "aliases": op.aliases})
    for manufacturer in facts.manufacturers:
        nodes[label["manufacturer"]].append({"iri": manufacturer.iri, "name": manufacturer.name,
                                             "spellings": manufacturer.spellings})
    for c in facts.causes:
        nodes[label["cause"]].append({"iri": c.iri, "label": c.label})
        if c.broader_iri:
            link("broader", c.iri, c.broader_iri)
    for category in facts.categories:
        nodes[label["category"]].append({"iri": category.iri, "label": category.label})
    read_as = {r.incident_iri: r.category for r in facts.readings}  # the model's reading: only after the decision (D40)
    for i in facts.incidents:
        reasons = significance.get(i.iri, [])
        nodes[label["incident"]].append({
            "iri": i.iri, "system": i.system, "report_number": i.report_number, "date": i.date, "state": i.state,
            "line_pipe": i.line_pipe, "fatalities": i.fatalities, "injuries": i.injuries, "cost_1984": i.cost_1984,
            "barrels": i.barrels, "hvl": i.hvl, "fire": i.fire, "explosion": i.explosion,
            "significant": bool(reasons),
            "significance_reasons": reasons, "gathering_type": i.gathering_type, "offshore": i.offshore,
            "installation_year": i.installation_year, "material": i.material,
            "read_cause_category": read_as.get(i.iri),  # None (no property) without a reading
        })
        link("reportedBy", i.iri, i.operator_iri)
        link("hasCause", i.iri, i.cause_iri)
        if i.mileage_unit_iri:
            link("inMileageUnit", i.iri, i.mileage_unit_iri)
        if i.manufacturer_iri:
            link("manufacturedBy", i.iri, i.manufacturer_iri)
    for found in facts.findings:
        nodes[label["finding"]].append({"iri": found.iri, "type": found.type, "quote": found.quote,
                                        "start": found.start, "end": found.end})
        link("hasFinding", found.incident_iri, found.iri)
    for s in facts.sections:
        nodes[label["section"]].append({"iri": s.iri, "number": s.number, "part": s.part, "title": s.title,
                                        "subpart": s.subpart, "subpart_title": s.subpart_title, "stub": s.stub,
                                        "text": s.text})
        for number in s.refers_to:
            if number in section_iri:
                link("refersTo", s.iri, section_iri[number])
    outcome_of = {o.violation_iri: o for o in facts.order_outcomes}  # the maintainer's hand labels (Decision 4)
    for order in facts.final_orders:
        nodes[label["final_order"]].append({"iri": order.iri, "cpf": order.cpf, "doc_type": order.doc_type,
                                            "date": order.date, "url": order.url, "words": order.words})
        link("finalOrderOf", order.iri, order.case_iri)
    for case in facts.cases:
        nodes[label["case"]].append({"iri": case.iri, "cpf": case.cpf, "case_type": case.case_type,
                                     "opened": case.opened, "region": case.region, "status": case.status,
                                     "closed": case.closed, "proposed_penalty": case.proposed_penalty,
                                     "assessed_penalty": case.assessed_penalty, "final_order": case.final_order})
        link("againstOperator", case.iri, case.operator_iri)
        for incident in case.names:
            link("names", case.iri, incident)
        for v in case.violations:
            nodes[label["alleged_violation"]].append({"iri": v.iri, "citation": v.citation,
                                                      "section_number": v.section_number, "paragraph": v.paragraph,
                                                      "paragraph_iri": v.paragraph_iri,
                                                      "paragraph_exact": v.paragraph_exact,
                                                      "version_iri": v.version_iri,
                                                      "wording_may_differ": v.wording_may_differ,
                                                      # beside the allegation, which stays: None without a label
                                                      "order_outcome": outcome_of[v.iri].outcome
                                                      if v.iri in outcome_of else None,
                                                      "outcome_source": outcome_of[v.iri].order_iri
                                                      if v.iri in outcome_of else None,
                                                      "outcome_where": outcome_of[v.iri].where
                                                      if v.iri in outcome_of else None})
            link("alleges", case.iri, v.iri)
            target = section_iri.get(v.section_number or "")
            if target in sections:
                link("cites", v.iri, target)
            if v.category_iri:
                link("inCategory", v.iri, v.category_iri)
    for m in facts.mileage:
        nodes[label["mileage"]].append({"iri": m.iri, "system": m.system, "year": m.year, "state": m.state,
                                        "miles": m.miles, "onshore_miles": m.onshore_miles,
                                        **{f"onshore_miles_{_snake(BUCKET_NAMES[decade])}": miles
                                           for decade, miles in m.by_decade.items()}})
        link("forOperator", m.iri, m.operator_iri)
    for mm in facts.material_mileage:
        nodes[label["material_mileage"]].append({
            "iri": mm.iri, "system": mm.system, "year": mm.year, "miles": mm.miles, "onshore_miles": mm.onshore_miles,
            **{f"onshore_miles_{_snake(MATERIAL_NAMES[material])}": miles for material, miles in mm.by_material.items()}})
        link("materialMileageFor", mm.iri, mm.operator_iri)
    section_of = {s.iri: s.iri for s in facts.sections} | {p.iri: s.iri for s in facts.sections for p in s.paragraphs}
    incidents = {i.iri for i in facts.incidents}
    for index, chunk in enumerate(chunks):
        row = {"iri": chunk.iri, "n": chunk.n, "text": chunk.text}
        if vectors is not None:
            row["embedding"] = vectors[index].tolist()
        if chunk.kind == "narrative":
            nodes[label["narrative_chunk"]].append(row)
            if chunk.parent_iri in incidents:
                link("hasNarrative", chunk.parent_iri, chunk.iri)
        else:
            nodes[label["rule_chunk"]].append(row | {"paragraph_iri": None if chunk.parent_iri in sections
                                                     else chunk.parent_iri})
            if chunk.parent_iri in section_of:
                link("hasText", section_of[chunk.parent_iri], chunk.iri)
    for name, rows in nodes.items():
        for row in rows:
            row["source"] = mapping["sources"][name]  # the node's named graph in the RDF build
    return nodes, rels


def expected_counts(nodes: dict[str, list[dict]], rels: dict[str, list[dict]]) -> dict[str, int]:
    """What a load should leave in the store: each label's node count, and each relationship type's count of distinct
    (from, to) pairs, since MERGE stores a repeated pair once."""
    return {**{label: len(rows) for label, rows in nodes.items()},
            **{kind: len({(row["from"], row["to"]) for row in rows}) for kind, rows in rels.items()}}


def reconcile(expected: dict[str, int], actual: dict[str, int], store: str) -> list[str]:
    """One line for each label or relationship type whose count in the build differs from the count read back from the
    store."""
    return [f"{label}: {expected.get(label, 0)} in the build, {actual.get(label, 0)} in {store}"
            for label in [*expected, *(label for label in actual if label not in expected)]
            if expected.get(label, 0) != actual.get(label, 0)]


def _chunks(rows: list[dict]) -> Iterator[list[dict]]:
    for start in range(0, len(rows), BATCH):
        yield rows[start:start + BATCH]


def relationship_query(kind: str, start: str, end: str) -> str:
    """Both ends are matched with their label, so each lookup uses the unique index on iri."""
    return (f"UNWIND $rows AS row MATCH (a:{start} {{iri: row.`from`}}) MATCH (b:{end} {{iri: row.`to`}}) "
            f"MERGE (a)-[:{kind}]->(b)")


def load(nodes: dict[str, list[dict]], rels: dict[str, list[dict]], driver, mapping: dict) -> dict[str, int]:
    """MERGE every node by IRI, then every relationship. Returns the node count per label and the relationship count
    per type, read back. A relationship row whose endpoint has no node is dropped by the MATCH, so it shows as a
    shortfall against `expected_counts`."""
    labels = list(nodes)
    with driver.session() as session:
        for name in [*labels, "Investigation"]:  # two saves of one run ID must not make two nodes
            session.run(f"CREATE CONSTRAINT {name.lower()}_iri IF NOT EXISTS "
                        f"FOR (n:{name}) REQUIRE n.iri IS UNIQUE").consume()
        for name, rows in nodes.items():
            for chunk in _chunks(rows):
                session.run(f"UNWIND $rows AS row MERGE (n:{name} {{iri: row.iri}}) SET n += row",
                            rows=chunk).consume()
        for kind, rows in rels.items():
            start, end = mapping["endpoints"][kind]
            for chunk in _chunks(rows):
                session.run(relationship_query(kind, start, end), rows=chunk).consume()
        found = {name: session.run(f"MATCH (n:{name}) RETURN count(n) AS c").single()["c"] for name in labels}
        found |= {kind: session.run(f"MATCH ()-[r:{kind}]->() RETURN count(r) AS c").single()["c"] for kind in rels}
        return found


def create_vector_indexes(driver, dim: int | None) -> list[str]:
    """Drop the two vector indexes, then create them (cosine, `dim` dimensions) once the chunks are loaded, and wait
    until they are online. `dim` None drops them and creates none, for a build without embeddings. Returns the
    names created."""
    with driver.session() as session:
        for name in VECTOR_INDEXES:
            session.run(f"DROP INDEX {name} IF EXISTS").consume()
        if dim is None:
            return []
        for name, label in VECTOR_INDEXES.items():
            session.run(f"CREATE VECTOR INDEX {name} IF NOT EXISTS FOR (n:{label}) ON (n.embedding) "
                        "OPTIONS {indexConfig: {`vector.dimensions`: $dim, `vector.similarity_function`: 'cosine'}}",
                        dim=dim).consume()
        session.run("CALL db.awaitIndexes(300)").consume()
    return list(VECTOR_INDEXES)


def save_assessments(driver, rows: list[dict]) -> int:
    """MERGE each risk assessment by IRI and link it to its operator: (:RiskAssessment)-[:ASSESSES]->(:Operator).

    A row carries the assessment's `iri`, its operator's IRI as `operator`, and the properties to store (everything
    but `operator`). Returns how many assessments were saved and linked: a row whose operator isn't in the graph is
    saved, but not counted.
    """
    saved = 0
    with driver.session() as session:
        session.run("CREATE CONSTRAINT riskassessment_iri IF NOT EXISTS "
                    "FOR (n:RiskAssessment) REQUIRE n.iri IS UNIQUE").consume()
        for chunk in _chunks(rows):
            batch = [{"iri": row["iri"], "operator": row["operator"],
                      "properties": {k: v for k, v in row.items() if k != "operator"}} for row in chunk]
            saved += session.run(
                "UNWIND $rows AS row MERGE (a:RiskAssessment {iri: row.iri}) SET a += row.properties "
                "WITH a, row MATCH (o:Operator {iri: row.operator}) MERGE (a)-[:ASSESSES]->(o) "
                "RETURN count(a) AS saved", rows=batch).single()["saved"]
    return saved


def save_communities(driver, communities: list[dict], system: str, as_of: date) -> int:
    """Replace the saved communities of `system` as of `as_of`: each one a (:Community) node, with its members linked
    (:Operator)-[:IN_COMMUNITY]->(:Community). A community carries its size, and its top causes and their shares.
    The delete and the writes are one transaction. Returns the number of operators linked."""
    rows = [{"iri": community_iri(system, as_of, c["community"]), "size": c["size"],
             "top_causes": [t["cause"] for t in c["top_causes"]], "top_shares": [t["share"] for t in c["top_causes"]],
             "members": [operator_iri(member) for member in c["members"]]} for c in communities]

    def replace(tx) -> int:
        tx.run("MATCH (c:Community {system: $system, as_of: $as_of}) DETACH DELETE c",
               system=system, as_of=as_of).consume()
        return tx.run(
            "UNWIND $rows AS row MERGE (c:Community {iri: row.iri}) "
            "SET c.system = $system, c.as_of = $as_of, c.size = row.size, c.top_causes = row.top_causes, "
            "c.top_shares = row.top_shares "
            "WITH c, row UNWIND row.members AS member MATCH (o:Operator {iri: member}) "
            "MERGE (o)-[:IN_COMMUNITY]->(c) RETURN count(*) AS links", rows=rows, system=system, as_of=as_of
        ).single()["links"]

    with driver.session() as session:
        session.run("CREATE CONSTRAINT community_iri IF NOT EXISTS "
                    "FOR (n:Community) REQUIRE n.iri IS UNIQUE").consume()
        return session.execute_write(replace)


def save_similarities(driver, links: dict[int, list[dict]], as_of: date) -> int:
    """Replace the saved look-alikes as of `as_of`. `links` gives, for each operator ID, its most similar operators,
    most similar first, as `{operator_id, similarity}` (more keys are ignored). Each becomes an
    (:Operator)-[:SIMILAR_TO]->(:Operator) link carrying the `score` (the similarity), the `as_of` date and the `rank`
    (1 is the most similar). The delete and the writes are one transaction. Returns the number of links written."""
    rows = [{"from": operator_iri(operator_id), "to": operator_iri(neighbour["operator_id"]),
             "score": neighbour["similarity"], "rank": rank}
            for operator_id, neighbours in links.items() for rank, neighbour in enumerate(neighbours, start=1)]

    def replace(tx) -> int:
        tx.run("MATCH (:Operator)-[r:SIMILAR_TO {as_of: $as_of}]->(:Operator) DELETE r", as_of=as_of).consume()
        return tx.run(
            "UNWIND $rows AS row MATCH (a:Operator {iri: row.`from`}) MATCH (b:Operator {iri: row.to}) "
            "CREATE (a)-[:SIMILAR_TO {score: row.score, as_of: $as_of, rank: row.rank}]->(b) RETURN count(*) AS links",
            rows=rows, as_of=as_of).single()["links"]

    with driver.session() as session:
        return session.execute_write(replace)
