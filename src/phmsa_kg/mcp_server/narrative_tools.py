"""The narrative tools: one incident's narrative with its coded cause and findings, and a search over every chunk.

Their results carry chunk text: that is their job, and the snapshot's narratives are scrubbed of personal data. Whether
a model's reading of the cause disagrees with PHMSA's code is computed here, in code, never by the model (D40).
"""

from __future__ import annotations

from datetime import date

from phmsa_kg.analytics.graph import AS_OF_LATEST
from phmsa_kg.mcp_server import guards
from phmsa_kg.mcp_server.evidence import Evidence, evidence
from phmsa_kg.mcp_server.graph_tools import _CAUSE_FILTER, TEXT_CHARS, GraphTools
from phmsa_kg.mcp_server.record_tools import incident_iri_of

POOL = 20  # candidates fetched for each result wanted, since filters drop some after the vector search
MAX_POOL = 1000

CODED = """
MATCH (i:Incident {iri: $iri})
OPTIONAL MATCH (i)-[:HAS_CAUSE]->(c:Cause)
OPTIONAL MATCH (c)-[:BROADER]->(parent:Cause)
RETURN i.iri AS iri, toString(i.date) AS date, coalesce(parent, c).label AS category, c.label AS detail,
       i.read_cause_category AS read_category
"""
CHUNKS = """
MATCH (:Incident {iri: $iri})-[:HAS_NARRATIVE]->(c:NarrativeChunk)
RETURN c.iri AS iri, c.n AS n, c.text AS text ORDER BY c.n, c.iri LIMIT $rows
"""
FINDINGS = """
MATCH (:Incident {iri: $iri})-[:HAS_FINDING]->(f:Finding)
RETURN f.iri AS iri, f.type AS type, f.quote AS quote, f.start AS start, f.end AS end ORDER BY f.start, f.iri LIMIT $rows
"""
NARRATIVE_INDEX = "SHOW INDEXES YIELD name, state WHERE name = 'narrative_chunks' AND state = 'ONLINE' RETURN name"
SEARCH = f"""
CALL db.index.vector.queryNodes('narrative_chunks', $pool, $vector) YIELD node, score
MATCH (i:Incident)-[:HAS_NARRATIVE]->(node)
WHERE i.date <= $as_of AND ($system IS NULL OR i.system = $system) AND ($state IS NULL OR i.state = $state)
  AND {_CAUSE_FILTER}
RETURN i.iri AS incident, node.iri AS iri, node.n AS n, substring(node.text, 0, $chars) AS text, score,
       toString(i.date) AS date
ORDER BY score DESC, iri LIMIT $k
"""


def disagrees(coded: str | None, read: str | None) -> bool | None:
    """Whether the model's reading of the cause category differs from the coded one: None when there is no reading."""
    if not read or not coded:
        return None
    return read.strip().upper() != coded.strip().upper()


class NarrativeTools:
    def __init__(self, graph: GraphTools):
        self.graph = graph

    def narrative_evidence(self, incident: str, as_of: date = AS_OF_LATEST) -> Evidence:
        """The incident's coded cause, its narrative chunks in order, and any findings with quotes and offsets.
        `incident` is `hl/20100181` or an incident IRI."""
        iri = incident_iri_of(incident)
        arguments = {"incident": incident, "as_of": as_of.isoformat()}

        def work(tx):
            coded = tx.run(CODED, iri=iri).data()
            return (coded, tx.run(CHUNKS, iri=iri, rows=guards.MAX_ROWS + 1).data(),  # one more, to know it was cut
                    tx.run(FINDINGS, iri=iri, rows=guards.MAX_ROWS).data())

        (coded, chunks, findings), build = self.graph._read(work)
        if not coded or coded[0]["date"] > as_of.isoformat():
            return evidence("narrative_evidence", arguments, {"found": False}, [], build)
        head = coded[0]
        truncated, chunks = len(chunks) > guards.MAX_ROWS, chunks[:guards.MAX_ROWS]
        values = {"found": True, "date": head["date"],
                  "coded_cause": {"category": head["category"], "detail": head["detail"]},
                  "chunks": [{"n": c["n"], "text": c["text"]} for c in chunks], "truncated": truncated,
                  "findings": [{"type": f["type"], "quote": f["quote"], "start": f["start"], "end": f["end"]}
                               for f in findings],
                  "reading_disagrees_with_code": disagrees(head["category"], head["read_category"])}
        if head["read_category"]:
            values["read_cause_category"] = head["read_category"]
        sources = [head["iri"], *(c["iri"] for c in chunks), *(f["iri"] for f in findings)]
        return evidence("narrative_evidence", arguments, values, sources, build)

    def search_narratives(self, text: str, k: int = 8, system: str | None = None, state: str | None = None,
                          cause: str | None = None, as_of: date = AS_OF_LATEST) -> Evidence:
        """The narrative chunks nearest in meaning to the text, with their incidents, filtered by system, state and
        top-level cause category, and by the as-of date. Needs the local embedding model in the server process."""
        k = max(1, min(k, guards.MAX_ROWS))
        system, state = (system or "").lower() or None, (state or "").upper() or None
        arguments = {"text": text, "k": k, "system": system, "state": state, "cause": cause,
                     "as_of": as_of.isoformat()}
        embedder = self.graph.embedder
        # embedded before the transaction opens, so the model's time doesn't count against the query's
        vector = embedder.embed([text])[0] if embedder is not None else None

        def work(tx):
            if vector is None or not tx.run(NARRATIVE_INDEX).data():
                return None
            return tx.run(SEARCH, pool=min(k * POOL, MAX_POOL), vector=vector, k=k, as_of=as_of,
                          system=system, state=state, cause=cause, chars=TEXT_CHARS).data()

        rows, build = self.graph._read(work)
        if rows is None:
            return evidence("search_narratives", arguments, {"found": False, "reason": "no vector index"}, [], build)
        values = {"found": bool(rows), "model": embedder.model_id,
                  "chunks": [{"incident": r["incident"], "date": r["date"], "n": r["n"], "score": r["score"],
                              "text": r["text"]} for r in rows]}
        return evidence("search_narratives", arguments, values, [r["incident"] for r in rows], build)
