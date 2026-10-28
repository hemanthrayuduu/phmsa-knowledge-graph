"""Answer the competency questions over the latest build (SPARQL) or over Neo4j (Cypher)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rdflib import Graph, URIRef

from phmsa_kg import config
from phmsa_kg.ids import cause_iri, incident_iri


def latest_graph(build_dir: Path | None = None) -> Graph:
    """The latest build's graph. Raises FileNotFoundError when nothing has been built."""
    build_dir = Path(build_dir or config.BUILD_DIR)
    build_id = (build_dir / "latest.txt").read_text().strip()
    return Graph().parse(build_dir / build_id / "facts.ttl")


def ask(cq: str, graph: Graph, incident: str | None = None) -> list[dict]:
    """Rows keyed by the query's variable names, with literals as Python values."""
    query = (config.QUERIES_DIR / f"{cq}.sparql").read_text()
    bindings = {"incident": URIRef(incident_iri(*incident.split("/")))} if incident else {}
    result: Any = graph.query(query, initBindings=bindings)  # rdflib types a SELECT's rows as a wide union
    return [{str(var): (row[var].toPython() if row[var] is not None else None) for var in result.vars}
            for row in result]


def ask_neo4j_cq3(driver) -> list[dict]:
    query = (config.QUERIES_DIR / "cq3.cypher").read_text()
    with driver.session() as session:
        return [record.data() for record in session.run(query, corrosion=cause_iri("CORROSION FAILURE"))]
