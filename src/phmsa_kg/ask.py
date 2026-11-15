"""Answer the competency questions over the latest build (SPARQL) or over Neo4j (Cypher)."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from rdflib import Graph, URIRef

from phmsa_kg import config
from phmsa_kg.analytics.units import FIRST_YEAR, LATEST_YEAR
from phmsa_kg.ids import cause_iri, incident_iri

# The named graphs each SPARQL question reads.
QUESTION_GRAPHS = {"cq1": ("ecfr",), "cq2": ("phmsa-incidents", "derived", "answer-key"),
                   "cq3": ("phmsa-incidents", "phmsa-enforcement", "ecfr", "vocabularies")}


def latest_graph(build_dir: Path | None = None, names: Iterable[str] | None = None) -> Graph:
    """The latest build's named graphs in `names`, or all of them, as one graph. Raises FileNotFoundError when nothing
    has been built."""
    build_dir = Path(build_dir or config.BUILD_DIR)
    out_dir = build_dir / (build_dir / "latest.txt").read_text().strip()
    files = json.loads((out_dir / "graphs.json").read_text())
    graph = Graph()
    for name in files if names is None else names:
        graph.parse(out_dir / files[name]["file"], format="nt")
    return graph


def ask(cq: str, graph: Graph, incident: str | None = None) -> list[dict]:
    """Rows keyed by the query's variable names, with literals as Python values."""
    query = (config.QUERIES_DIR / f"{cq}.sparql").read_text()
    bindings = {"incident": URIRef(incident_iri(*incident.split("/")))} if incident else {}
    result: Any = graph.query(query, initBindings=bindings)  # rdflib types a SELECT's rows as a wide union
    return [{str(var): (row[var].toPython() if row[var] is not None else None) for var in result.vars}
            for row in result]


def ask_neo4j_cq3(driver) -> list[dict]:
    query = (config.QUERIES_DIR / "cq3.cypher").read_text()
    corrosion = cause_iri("CORROSION FAILURE")
    with driver.session() as session:  # a read transaction: a query file can't write by mistake (D41)
        return session.execute_read(lambda tx: [record.data() for record in tx.run(query, corrosion=corrosion)])


def ask_neo4j_cq4(driver, system: str, state: str | None = None, first_year: int = FIRST_YEAR,
                  last_year: int = LATEST_YEAR) -> list[dict]:
    """Incidents, mile-years and the rate per 1,000 mile-years by installation decade, for one system and, if given,
    one state. The rows come in decade order."""
    query = (config.QUERIES_DIR / "cq4.cypher").read_text()
    with driver.session() as session:  # a read transaction (D41)
        return session.execute_read(lambda tx: [record.data() for record in tx.run(query, system=system, state=state, first_year=first_year,
                                                         last_year=last_year, as_of=None, cause=None)])


def ask_neo4j_cq4_material(driver, system: str, first_year: int = FIRST_YEAR, last_year: int = LATEST_YEAR) -> list[dict]:
    """Incidents, mile-years and the rate per 1,000 mile-years by material group (steel, plastic, other), then the
    incidents with no material (unknown, with no rate), for one system. Part D has no state."""
    query = (config.QUERIES_DIR / "cq4-material.cypher").read_text()
    with driver.session() as session:  # a read transaction (D41)
        return session.execute_read(lambda tx: [record.data() for record in tx.run(query, system=system, first_year=first_year,
                                                         last_year=last_year, as_of=None, cause=None)])


def ask_neo4j_cq4_manufacturer(driver, system: str, state: str | None = None, first_year: int = FIRST_YEAR,
                               last_year: int = LATEST_YEAR) -> list[dict]:
    """The line-pipe incidents that name a manufacturer, counted by manufacturer with their shares (no rates), for one
    system and, if given, one state. The most incidents first."""
    query = (config.QUERIES_DIR / "cq4-manufacturer.cypher").read_text()
    with driver.session() as session:  # a read transaction (D41)
        return session.execute_read(lambda tx: [record.data() for record in tx.run(query, system=system, state=state, first_year=first_year,
                                                         last_year=last_year, as_of=None)])
