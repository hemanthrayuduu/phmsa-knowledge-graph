"""Copy the graph into an empty Neo4j for a hosted copy, without the incident narratives.

A narrative is free text that a person wrote, and a name without a title can remain in one (`data/README.md`). The
hosted page never shows narratives, so they stay out, and so do the saved investigations that quote one. The records are
copied into a new database, because a deleted record's text stays in Neo4j's files until something overwrites it.

    python -m phmsa_kg.load.hosted_copy SOURCE_URI TARGET_URI

`HOSTED_COPY_SOURCE_PASSWORD` and `HOSTED_COPY_TARGET_PASSWORD` hold the passwords, when there are any. The source is
only read. The target must be empty.
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from typing import Any

import neo4j

from phmsa_kg.snapshot.scrub import find_names

NARRATIVE = "NarrativeChunk"
NARRATIVE_TOOLS = ("narrative_evidence", "search_narratives")
BATCH = 2000


def shareable(label: str, properties: dict[str, Any]) -> bool:
    """Whether a hosted copy may hold this record."""
    if label == NARRATIVE:
        return False
    if label != "Investigation":
        return True
    ledger = json.loads(properties.get("ledger_json") or "[]")
    if any(item.get("tool") in NARRATIVE_TOOLS or NARRATIVE in json.dumps(item.get("arguments")) for item in ledger):
        return False
    text = " ".join(str(properties.get(name) or "") for name in ("question", "brief_json", "ledger_json"))
    return not find_names([("investigation", str(properties.get("iri")), text)])


def _read(session: neo4j.Session, query: str, **parameters: Any) -> list[dict[str, Any]]:
    return session.execute_read(lambda tx: [dict(row) for row in tx.run(query, **parameters)])  # type: ignore[arg-type]


def _write(session: neo4j.Session, query: str, rows: list[Any]) -> None:
    for start in range(0, len(rows), BATCH):
        session.run(query, rows=rows[start:start + BATCH]).consume()  # type: ignore[arg-type]


def _schema(session: neo4j.Session) -> tuple[list[str], list[str]]:
    constraints = _read(session, "SHOW CONSTRAINTS YIELD createStatement, labelsOrTypes RETURN *")
    indexes = _read(session, "SHOW INDEXES YIELD createStatement, labelsOrTypes, owningConstraint, type "
                             "WHERE owningConstraint IS NULL AND type <> 'LOOKUP' RETURN *")
    return tuple([row["createStatement"] for row in rows if NARRATIVE not in (row["labelsOrTypes"] or [])]
                 for rows in (constraints, indexes))  # type: ignore[return-value]


def copy_graph(source: neo4j.Session, target: neo4j.Session) -> dict[str, Counter[str]]:
    """Copy every shareable record, and every relationship between two of them. Returns what was copied and what was
    left out, by label and relationship type. Raises when the target isn't empty, or ends up with other counts."""
    if _read(target, "MATCH (n) RETURN n LIMIT 1"):
        raise SystemExit("The target database isn't empty.")
    copied: Counter[str] = Counter()
    left_out: Counter[str] = Counter()
    constraints, indexes = _schema(source)
    for statement in constraints:
        target.run(statement).consume()  # type: ignore[arg-type]
    label_of: dict[str, str] = {}
    for label in [row["label"] for row in _read(source, "MATCH (n) RETURN DISTINCT labels(n)[0] AS label")]:
        rows = [row["p"] for row in _read(source, f"MATCH (n:`{label}`) RETURN properties(n) AS p")]
        kept = [row for row in rows if shareable(label, row)]
        _write(target, f"UNWIND $rows AS row CREATE (n:`{label}`) SET n = row", kept)
        label_of.update((row["iri"], label) for row in kept if "iri" in row)
        copied[label], left_out[label] = len(kept), len(rows) - len(kept)
    for kind in [row["kind"] for row in _read(source, "MATCH ()-[r]->() RETURN DISTINCT type(r) AS kind")]:
        rows = _read(source, f"MATCH (a)-[r:`{kind}`]->(b) RETURN a.iri AS a, b.iri AS b, properties(r) AS p")
        ends: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for row in rows:
            if row["a"] in label_of and row["b"] in label_of:
                ends.setdefault((label_of[row["a"]], label_of[row["b"]]), []).append(row)
        for (start, end), kept in ends.items():
            _write(target, f"UNWIND $rows AS row MATCH (a:`{start}` {{iri: row.a}}), (b:`{end}` {{iri: row.b}}) "
                           f"CREATE (a)-[r:`{kind}`]->(b) SET r = row.p", kept)
        copied[kind] = sum(map(len, ends.values()))
        left_out[kind] = len(rows) - copied[kind]
    for statement in indexes:
        target.run(statement).consume()  # type: ignore[arg-type]
    target.run("CALL db.awaitIndexes(300)").consume()
    found = Counter({row["name"]: row["n"] for row in _read(
        target, "MATCH (n) RETURN labels(n)[0] AS name, count(*) AS n "
                "UNION ALL MATCH ()-[r]->() RETURN type(r) AS name, count(*) AS n")})
    if found != +copied:
        raise SystemExit(f"The copy doesn't match its source: {dict((+copied) - found)} missing.")
    return {"copied": +copied, "left out": +left_out}


def main() -> int:
    source_uri, target_uri = sys.argv[1:3]
    source_auth, target_auth = (("neo4j", os.environ.get(f"HOSTED_COPY_{side}_PASSWORD", ""))
                                for side in ("SOURCE", "TARGET"))
    with (neo4j.GraphDatabase.driver(source_uri, auth=source_auth) as source,
          neo4j.GraphDatabase.driver(target_uri, auth=target_auth) as target,
          source.session() as reading, target.session() as writing):
        for what, counts in copy_graph(reading, writing).items():
            print(f"{what}: " + ", ".join(f"{name} {n:,}" for name, n in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
