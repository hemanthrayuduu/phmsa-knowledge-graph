"""The rules store behind the rule tools: GraphDB when it holds the latest build, rdflib over the rules graphs when not.

Both answer the same SPARQL. `RdflibRules` loads only the `ecfr`, `vocabularies` and `ontology` graphs of the latest
build (about 37,000 triples, 40 MB), against about 450 MB for every GraphDB-flagged graph. A binding goes in as a
`VALUES` clause with escaped IRIs and literals, never by text replacement, and the free-form `sparql` tool accepts only
what rdflib's parser reads as a SELECT, ASK, CONSTRUCT or DESCRIBE query.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any, Protocol

from rdflib import Graph, Literal, URIRef
from rdflib.plugins.sparql import algebra
from rdflib.plugins.sparql.parser import parseQuery

from phmsa_kg import config
from phmsa_kg.ids import build_iri
from phmsa_kg.mcp_server import guards

RULES_GRAPHS = ("ecfr", "vocabularies", "ontology")
QUERY_KINDS = {"SelectQuery": "SELECT", "AskQuery": "ASK", "ConstructQuery": "CONSTRUCT", "DescribeQuery": "DESCRIBE"}
DEFAULT_LIMIT = 50
PREFIXES = f"PREFIX kg: <{config.ONT}>\nPREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
MARKER = "#BINDINGS#"  # where a query template takes its VALUES clause


class RulesError(Exception):
    """A query the store refuses or can't finish: the message is for the model, so it names no secret."""


class RulesStore(Protocol):
    store: str  # "graphdb" or "rdflib"
    build_id: str

    def select(self, query: str, bindings: dict[str, Any] | None = None) -> list[dict]: ...

    def run(self, query: str) -> dict[str, Any]: ...


def latest_dir(build_dir: Path | None = None) -> Path:
    build_dir = Path(build_dir or config.BUILD_DIR)
    return build_dir / (build_dir / "latest.txt").read_text().strip()


def term(value: Any) -> str:
    """One bound value as SPARQL: an IRI (a `URIRef`) or a literal, escaped. A string is always a literal."""
    if isinstance(value, URIRef):
        return value.n3()  # raises for a character no IRI may hold
    if value is None:
        return "UNDEF"
    return Literal(value).n3()  # a date, number or string, with its datatype and quotes escaped


def values_clause(bindings: dict[str, Any] | None) -> str:
    """`VALUES (?a ?b) { (<x> "y") }` for the bindings, or nothing when there are none."""
    if not bindings:
        return ""
    names = list(bindings)
    return f"VALUES ({' '.join('?' + name for name in names)}) {{ ({' '.join(term(bindings[n]) for n in names)}) }}"


def bound(query: str, bindings: dict[str, Any] | None) -> str:
    """The query with its bindings in a VALUES clause where the template's marker is."""
    if MARKER not in query:
        if bindings:
            raise RulesError("the query has no place for bindings")
        return PREFIXES + query
    return PREFIXES + query.replace(MARKER, values_clause(bindings))


def checked(query: str) -> tuple[str, str]:
    """The query to run and its kind (SELECT, ASK, CONSTRUCT or DESCRIBE), or a RulesError. The check is rdflib's
    parser and algebra, never the text: an update, a query that doesn't parse, or anything else is refused. A query with
    no LIMIT gets `LIMIT 50` (not an ASK)."""
    try:
        translated = algebra.translateQuery(parseQuery(query))
    except Exception as failure:  # noqa: BLE001  the parser raises its own types for anything it can't read
        raise RulesError("The query isn't a SPARQL SELECT, ASK, CONSTRUCT or DESCRIBE query that parses, so it was "
                         f"refused ({type(failure).__name__}).") from None
    kind = QUERY_KINDS.get(translated.algebra.name)
    if kind is None:
        raise RulesError("Only SELECT, ASK, CONSTRUCT and DESCRIBE queries are allowed.")
    node = translated.algebra.p
    limited = False
    while node is not None:
        if getattr(node, "name", None) == "Slice" and node.get("length") is not None:
            limited = True
            break
        node = node.get("p") if hasattr(node, "get") else None
    if kind == "ASK" or limited:
        return query, kind
    limited_query = f"{query.rstrip()}\nLIMIT {DEFAULT_LIMIT}"
    try:
        parseQuery(limited_query)
    except Exception:  # noqa: BLE001  a query that can't take a trailing LIMIT (a trailing VALUES clause)
        raise RulesError("The query has no LIMIT and one can't be added to it; add LIMIT 50.") from None
    return limited_query, kind


def _plain(value: Any) -> Any:
    return value.toPython() if isinstance(value, Literal) else str(value) if isinstance(value, URIRef) else value


def _cap(rows: list, kind: str) -> dict[str, Any]:
    truncated = len(rows) > guards.MAX_ROWS
    return {"kind": kind, "rows": rows[: guards.MAX_ROWS], "truncated": truncated}


class RdflibRules:
    """The rules graphs of the latest build, in memory. A query runs on a worker thread, and the caller waits at most
    `guards.TIMEOUT` seconds. rdflib can't stop a query, so while a timed-out one still runs, new ones are refused."""

    store = "rdflib"

    def __init__(self, build_dir: Path | None = None, graph: Graph | None = None, build_id: str = "unknown"):
        if graph is None:
            out_dir = latest_dir(build_dir)
            files = json.loads((out_dir / "graphs.json").read_text())
            graph = Graph()
            for name in RULES_GRAPHS:
                graph.parse(out_dir / files[name]["file"], format="nt")
            build_id = str(json.loads((out_dir / "build.json").read_text())["build_id"])
        self.graph = graph
        self.build_id = build_id
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rules")
        self._pending: Future | None = None
        self._lock = threading.Lock()

    def _query(self, text: str):
        return self.graph.query(text)

    def _execute(self, text: str, kind: str) -> dict[str, Any]:
        result: Any = self._query(text)
        if kind == "ASK":
            return {"kind": kind, "rows": [{"boolean": bool(result.askAnswer)}], "truncated": False}
        if kind == "SELECT":
            names = [str(v) for v in result.vars]
            rows = []
            for row in result:  # stop reading at one row more than the limit
                rows.append({n: _plain(row[n]) if row[n] is not None else None for n in names})
                if len(rows) > guards.MAX_ROWS:
                    break
            return _cap(rows, kind)
        triples = []
        for s, p, o in result:
            triples.append({"subject": _plain(s), "predicate": _plain(p), "object": _plain(o)})
            if len(triples) > guards.MAX_ROWS:
                break
        return _cap(triples, kind)

    def _timed(self, text: str, kind: str) -> dict[str, Any]:
        with self._lock:
            if self._pending is not None and not self._pending.done():
                raise RulesError("An earlier query is still running after its time limit, so no new one starts. "
                                 "Try again shortly.")
            self._pending = self._pool.submit(self._execute, text, kind)
            pending = self._pending
        try:
            return pending.result(timeout=guards.TIMEOUT)
        except FutureTimeout:
            raise RulesError(f"The query took longer than {guards.TIMEOUT} seconds, so it was stopped.") from None

    def select(self, query: str, bindings: dict[str, Any] | None = None) -> list[dict]:
        return self._timed(bound(query, bindings), "SELECT")["rows"]

    def run(self, query: str) -> dict[str, Any]:
        text, kind = checked(query)
        return self._timed(text, kind)


class GraphDBRules:
    """GraphDB as the read-only user `phmsa-reader`."""

    store = "graphdb"

    def __init__(self, build_id: str = "unknown"):
        self.build_id = build_id

    def select(self, query: str, bindings: dict[str, Any] | None = None) -> list[dict]:
        from phmsa_kg.load.graphdb import select_as_reader

        return _cap(select_as_reader(bound(query, bindings))["rows"], "SELECT")["rows"]

    def run(self, query: str) -> dict[str, Any]:
        from phmsa_kg.load.graphdb import select_as_reader

        text, kind = checked(query)
        answer = select_as_reader(text, timeout=guards.TIMEOUT)
        return _cap(answer["rows"], kind)


def graphdb_holds(build_id: str) -> bool:
    """Whether GraphDB's provenance graph names this build."""
    from phmsa_kg.load.graphdb import select_as_reader

    try:
        answer = select_as_reader(f"ASK {{ GRAPH ?g {{ <{build_iri(build_id)}> a <{config.ONT}Build> }} }}",
                                  timeout=guards.TIMEOUT)
    except Exception:  # noqa: BLE001  any failure means GraphDB can't be relied on: rdflib answers instead
        return False
    return bool(answer["rows"] and answer["rows"][0].get("boolean"))


def open_rules(build_dir: Path | None = None) -> RulesStore | None:
    """GraphDB when it is usable and holds the latest build, rdflib over the latest build otherwise, and None when
    nothing has been built. The store says which it is, and every rule tool's values repeat it."""
    from phmsa_kg.load.graphdb import graphdb_unavailable

    try:
        out_dir = latest_dir(build_dir)
        build_id = str(json.loads((out_dir / "build.json").read_text())["build_id"])
        if graphdb_unavailable() is None and graphdb_holds(build_id):
            return GraphDBRules(build_id)
        return RdflibRules(build_dir)
    except (FileNotFoundError, KeyError, ValueError):
        return None
