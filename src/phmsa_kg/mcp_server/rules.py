"""The rules store behind the rule tools: GraphDB when it holds the latest build, rdflib over the rules graphs when not.

Both answer the same SPARQL. `RdflibRules` loads only the `ecfr`, `vocabularies` and `ontology` graphs of the latest
build (about 37,000 triples, 40 MB), against about 450 MB for every GraphDB-flagged graph. A binding goes in as a
`VALUES` clause with escaped IRIs and literals, never by text replacement.

The free-form `sparql` tool is sandboxed by `checked`, which reads the query through rdflib's parser and algebra, never
the text alone. It accepts only a SELECT, ASK, CONSTRUCT or DESCRIBE query, and refuses anything that could reach
past the loaded rule graphs or run without bound:
- `SERVICE` (a `ServiceGraphPattern` anywhere in the algebra, and the word outside string literals): a call from the
  server or GraphDB to another host
- `FROM` and `FROM NAMED` (a dataset clause): the tool reads the loaded rule graphs only
- unbounded property paths: `*` and `+` (`ZeroOrMore`, `OneOrMore`) and `!` (a `NegatedPath`)
Its top-level LIMIT is clamped to 50, or `LIMIT 50` is added. On GraphDB it also keeps PHMSA's significance flag, the
answer key, out of reach (see `_answer_key_refusal`).
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any, Protocol, TypeVar

from pyparsing import ParseResults
from rdflib import BNode, Graph, Literal, URIRef, Variable
from rdflib.paths import AlternativePath, InvPath, MulPath, NegatedPath, OneOrMore, SequencePath, ZeroOrMore
from rdflib.paths import Path as PropertyPath
from rdflib.plugins.sparql import algebra
from rdflib.plugins.sparql.parser import expandUnicodeEscapes, parseQuery
from rdflib.plugins.sparql.parserutils import CompValue
from rdflib.plugins.sparql.sparql import Query

from phmsa_kg import config
from phmsa_kg.ids import build_iri
from phmsa_kg.mcp_server import guards

RULES_GRAPHS = ("ecfr", "vocabularies", "ontology")  # no incident graph: rdflib never holds the answer key
QUERY_KINDS = {"SelectQuery": "SELECT", "AskQuery": "ASK", "ConstructQuery": "CONSTRUCT", "DescribeQuery": "DESCRIBE"}
DEFAULT_LIMIT = 50
PREFIXES = f"PREFIX kg: <{config.ONT}>\nPREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
MARKER = "#BINDINGS#"  # where a query template takes its VALUES clause
REFUSED_NODES = {"ServiceGraphPattern": "SERVICE"}  # algebra nodes refused anywhere in a query
UNBOUNDED_PATHS = {ZeroOrMore: "*", OneOrMore: "+"}  # path modifiers with no bound on the length (`?` has one)
ANSWER_KEY = "phmsaSignificantFlag"  # kg:phmsaSignificantFlag, PHMSA's own significance label
STILL_RUNNING = "An earlier query is still running after its time limit, so no new one starts. Try again shortly."

Bindings = dict[str, Any] | list[dict[str, Any]] | None  # one row of names and values, or several rows
T = TypeVar("T")

_SERVICE_WORD = re.compile(r"(?<![\w?$:\-])SERVICE(?![\w:\-])", re.IGNORECASE)  # not ?service nor t:service-line
_TOKENS = re.compile(  # SPARQL's comments, strings and IRIs as its grammar has them, then words and single characters
    r"(?P<comment>#[^\r\n]*)"
    r"|(?P<string>'''(?:'{0,2}(?:[^'\\]|\\.))*'''|\"\"\"(?:\"{0,2}(?:[^\"\\]|\\.))*\"\"\""
    r"|'(?:[^'\\\r\n]|\\.)*'|\"(?:[^\"\\\r\n]|\\.)*\")"
    r"|(?P<iri><[^<>\"{}|^`\\\x00-\x20]*>)"
    r"|(?P<word>(?:[^\s{}()<>\"'#,;\[\]\\]|\\.)+)"
    r"|(?P<other>[\s\S])")


class RulesError(Exception):
    """A query the store refuses or can't finish: the message is for the model, so it names no secret."""


class RulesStore(Protocol):
    store: str  # "graphdb" or "rdflib"
    build_id: str
    keeps_time: bool  # whether `run` holds itself to guards.TIMEOUT (the server does it otherwise)

    def select(self, query: str, bindings: Bindings = None) -> list[dict]: ...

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


def values_clause(bindings: Bindings) -> str:
    """`VALUES (?a ?b) { (<x> "y") }` for one row of bindings or several (each naming the same variables), or nothing
    when there are none."""
    rows = [bindings] if isinstance(bindings, dict) else list(bindings or [])
    if not rows or not rows[0]:
        return ""
    names = list(rows[0])
    if any(list(row) != names for row in rows):
        raise RulesError("every row of bindings must name the same variables")
    body = " ".join(f"({' '.join(term(row[name]) for name in names)})" for row in rows)
    return f"VALUES ({' '.join('?' + name for name in names)}) {{ {body} }}"


def bound(query: str, bindings: Bindings) -> str:
    """The query with its bindings in a VALUES clause where the template's marker is."""
    if isinstance(bindings, list) and not bindings:
        raise RulesError("no rows to bind")  # no VALUES clause would match every row instead of none
    if MARKER not in query:
        if bindings:
            raise RulesError("the query has no place for bindings")
        return PREFIXES + query
    return PREFIXES + query.replace(MARKER, values_clause(bindings))


def _translate(text: str) -> tuple[Query, str]:
    """rdflib's algebra for a query and its kind, or a RulesError for anything that isn't a query that parses."""
    try:
        translated = algebra.translateQuery(parseQuery(text))
    except Exception as failure:  # noqa: BLE001  the parser raises its own types for anything it can't read
        raise RulesError("The query isn't a SPARQL SELECT, ASK, CONSTRUCT or DESCRIBE query that parses, so it was "
                         f"refused ({type(failure).__name__}).") from None
    kind = QUERY_KINDS.get(translated.algebra.name)
    if kind is None:
        raise RulesError("Only SELECT, ASK, CONSTRUCT and DESCRIBE queries are allowed.")
    return translated, kind


def _parts(node: Any) -> Iterator[Any]:
    """Everything in a query's algebra: its nodes, expressions (a FILTER's EXISTS pattern too), subqueries, terms,
    triples and property paths, and the parse tree a node keeps (a SERVICE pattern's)."""
    stack, seen = [node], set()
    while stack:
        item = stack.pop()
        if isinstance(item, dict | list | tuple | set | frozenset | ParseResults | PropertyPath):
            if id(item) in seen:
                continue
            seen.add(id(item))
        yield item
        if isinstance(item, dict):  # a CompValue: a node or an expression
            stack.extend(dict.values(item))
        elif isinstance(item, list | tuple | set | frozenset | ParseResults):
            stack.extend(item)
        elif isinstance(item, MulPath):
            stack.append(item.path)
        elif isinstance(item, InvPath):
            stack.append(item.arg)
        elif isinstance(item, SequencePath | AlternativePath | NegatedPath):
            stack.extend(item.args)


def _field(node: CompValue, name: str) -> Any:
    return dict.get(node, name)  # CompValue.get answers the name itself for a missing field


def _code(text: str) -> str:
    """The text with its strings, IRIs and comments blanked out: the rule graphs hold IRIs like .../service-line."""
    return "".join(" " * len(m.group()) if m.lastgroup in ("string", "iri", "comment") else m.group()
                   for m in _TOKENS.finditer(text))


def _texts(query: str) -> tuple[str, str]:
    """The query as sent and with its \\u escapes expanded, as the parser reads it."""
    try:
        return query, expandUnicodeEscapes(query)
    except ValueError:  # an escape no code point has: the parser refuses it too
        return query, query


def _unsafe(translated: Query, texts: tuple[str, ...]) -> str | None:
    """Why the query is refused on any store, or None."""
    for part in _parts(translated.algebra):
        if isinstance(part, CompValue):
            if part.name in REFUSED_NODES:
                return (f"{REFUSED_NODES[part.name]} isn't allowed: the tool never calls another host, and reads the "
                        "loaded rule graphs only.")
            if _field(part, "datasetClause"):
                return "FROM and FROM NAMED aren't allowed: the tool reads the loaded rule graphs only."
            if part.name == "PathNegatedPropertySet" or (part.name == "PathElt"
                                                          and _field(part, "mod") in UNBOUNDED_PATHS):
                return "Unbounded property paths (*, + and !) aren't allowed; use a fixed path such as kg:a/kg:b."
        elif isinstance(part, NegatedPath) or (isinstance(part, MulPath) and part.mod in UNBOUNDED_PATHS):
            return "Unbounded property paths (*, + and !) aren't allowed; use a fixed path such as kg:a/kg:b."
    if any(_SERVICE_WORD.search(_code(text)) for text in texts):  # a second check, should the algebra miss one
        return "SERVICE isn't allowed (the keyword appears in the query): the tool never calls another host."
    return None


def _answer_key_refusal(translated: Query, kind: str, texts: tuple[str, ...]) -> str | None:
    """Why GraphDB refuses the query while it holds PHMSA's significance flag (the answer key), or None.

    TODO(Task 7): Task 7 moves kg:phmsaSignificantFlag into the `answer-key` graph, which GraphDB never receives. Then
    relax all three refusals here: the mention of the flag, DESCRIBE, and a variable in a triple's predicate.
    """
    if kind == "DESCRIBE":
        return "DESCRIBE isn't allowed on GraphDB: it returns every property, the answer key among them."
    needle = ANSWER_KEY.lower()
    if any(needle in text.lower() for text in texts):
        return "The query names PHMSA's significance flag, the answer key, which no tool reads."
    parts = list(_parts(translated.algebra))
    if any(isinstance(part, URIRef | Literal) and needle in str(part).lower() for part in parts):  # prefixes expanded
        return "The query names PHMSA's significance flag, the answer key, which no tool reads."
    if any(isinstance(predicate, Variable) for predicate in _predicates(parts)):
        return ("A variable predicate isn't allowed on GraphDB: it would reach PHMSA's significance flag, the answer "
                "key. Name each predicate.")
    return None


def _predicates(parts: list[Any]) -> Iterator[Any]:
    """The predicate of every triple pattern: a `BGP`'s, and a `TriplesBlock`'s that a FILTER's EXISTS keeps as parsed
    (its terms in one flat list, which rdflib's `triples` groups in threes)."""
    for part in parts:
        if isinstance(part, CompValue) and part.name in ("BGP", "TriplesBlock"):
            found = _field(part, "triples") or []
            if part.name == "TriplesBlock":
                try:
                    found = algebra.triples(found)
                except Exception:  # noqa: BLE001  terms that aren't whole triples: say nothing is safe
                    yield Variable("unreadable")
                    continue
            for triple in found:
                yield triple[1]


def _top_slice(translated: Query) -> CompValue | None:
    """The query's own LIMIT and OFFSET (a subquery's don't count), or None."""
    root = translated.algebra.p
    return root if isinstance(root, CompValue) and root.name == "Slice" else None


def _shape(node: Any, blanks: dict[BNode, int]) -> Any:
    """The algebra in a form two parses of the same query agree on: blank nodes numbered in order."""
    if isinstance(node, dict):
        return getattr(node, "name", None), tuple((k, _shape(v, blanks)) for k, v in dict.items(node) if k != "_vars")
    if isinstance(node, list | tuple | ParseResults):
        return tuple(_shape(v, blanks) for v in node)
    if isinstance(node, set | frozenset):
        return frozenset(node)
    if isinstance(node, BNode):
        return "_:", blanks.setdefault(node, len(blanks))
    if isinstance(node, PropertyPath):
        return "path", str(node)
    return node


def _without_limit(translated: Query) -> Any:
    """The query's algebra without its top-level slice."""
    root, top = translated.algebra, _top_slice(translated)
    rest = {k: v for k, v in dict.items(root) if k not in ("p", "_vars")}
    return _shape(rest, {}), _shape(top.p if top is not None else root.p, {})


def _with_limit(text: str) -> str:
    """The text with its top-level LIMIT set to 50, or with `LIMIT 50` added (before a trailing VALUES clause). Only
    the tokens outside every brace count: a subquery's LIMIT, a string, an IRI and a comment are left alone."""
    code = [m for m in _TOKENS.finditer(text) if m.lastgroup != "comment" and not m.group().isspace()]
    depth, limit, values = 0, None, None
    for i, token in enumerate(code):
        if token.group() == "{":
            depth += 1
        elif token.group() == "}":
            depth -= 1
        elif depth == 0 and token.lastgroup == "word":
            word = token.group().upper()
            if word == "LIMIT" and i + 1 < len(code) and re.fullmatch(r"[0-9]+", code[i + 1].group()):
                limit = code[i + 1]
            elif word == "VALUES":
                values = token
    if limit is not None:
        return f"{text[:limit.start()]}{DEFAULT_LIMIT}{text[limit.end():]}"
    if values is not None:
        return f"{text[:values.start()]}LIMIT {DEFAULT_LIMIT}\n{text[values.start():]}"
    return f"{text.rstrip()}\nLIMIT {DEFAULT_LIMIT}"


def _limited(text: str, translated: Query, kind: str) -> tuple[str, Query]:
    """The text with a top-level LIMIT of at most 50, and its algebra. A new text must read, in rdflib's algebra, as
    the same query with only its LIMIT changed, or it is refused."""
    top = _top_slice(translated)
    if kind == "ASK" or translated.algebra.p is None:  # a yes or no, or a DESCRIBE of IRIs alone: nothing to limit
        return text, translated
    if top is not None and top.length is not None and top.length <= DEFAULT_LIMIT:
        return text, translated
    limited = _with_limit(text)
    try:
        again, again_kind = _translate(limited)
        new_top = _top_slice(again)
        same = (again_kind == kind and new_top is not None and new_top.length == DEFAULT_LIMIT
                and new_top.start == (top.start if top is not None else 0)
                and _without_limit(again) == _without_limit(translated))
    except (RulesError, RecursionError):
        same = False
    if not same:
        raise RulesError(f"The query's LIMIT couldn't be set to {DEFAULT_LIMIT}; give it LIMIT {DEFAULT_LIMIT} or less.")
    return limited, again


def _refuse(translated: Query, kind: str, text: str, graphdb: bool) -> None:
    texts = _texts(text)
    reason = _unsafe(translated, texts) or (_answer_key_refusal(translated, kind, texts) if graphdb else None)
    if reason:
        raise RulesError(reason)


def checked(query: str, graphdb: bool = False) -> tuple[str, str]:
    """The query to run and its kind (SELECT, ASK, CONSTRUCT or DESCRIBE), or a RulesError. The check is rdflib's
    parser and algebra: an update, a query that doesn't parse, SERVICE, FROM, an unbounded property path, and on
    GraphDB anything that could read the answer key, are refused. The top-level LIMIT is clamped to 50, or LIMIT 50
    is added (not to an ASK). A changed text is checked again, as the store will read it."""
    translated, kind = _translate(query)
    _refuse(translated, kind, query, graphdb)
    text, final = _limited(query, translated, kind)
    if text != query:
        _refuse(final, kind, text, graphdb)
    return text, kind


def _plain(value: Any) -> Any:
    return value.toPython() if isinstance(value, Literal) else str(value) if isinstance(value, URIRef) else value


def _answer(rows: list, kind: str, clamped: bool) -> dict[str, Any]:
    """The free-form answer, at most `guards.MAX_ROWS` rows. `truncated` says rows may be left out: more were read,
    or a SELECT filled the LIMIT that `checked` set in place of the query's own."""
    truncated = len(rows) > guards.MAX_ROWS or (clamped and kind == "SELECT" and len(rows) >= DEFAULT_LIMIT)
    return {"kind": kind, "rows": rows[: guards.MAX_ROWS], "truncated": truncated}


class _Lane:
    """One worker thread for a kind of query. The caller waits at most `guards.TIMEOUT` seconds. rdflib can't stop a
    query, so while one that outlived its limit still runs, the lane refuses new ones; other lanes go on."""

    def __init__(self, name: str):
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
        self._lock = threading.Lock()
        self.overdue: Future | None = None  # the query that outlived its limit, while it still runs

    def run(self, work: Callable[..., T], *args: Any) -> T:
        with self._lock:
            if self.overdue is not None and not self.overdue.done():
                raise RulesError(STILL_RUNNING)
            pending = self._pool.submit(work, *args)
        try:
            return pending.result(timeout=guards.TIMEOUT)
        except FutureTimeout:
            if not pending.cancel():  # it started (one that waited its turn is dropped)
                with self._lock:
                    self.overdue = pending
            raise RulesError(f"The query took longer than {guards.TIMEOUT} seconds, so it was stopped.") from None


class RdflibRules:
    """The rules graphs of the latest build, in memory. The rule tools' fixed queries and the free-form `sparql` tool
    run on separate lanes, so a free-form query that runs on past its limit never blocks a rule tool."""

    store = "rdflib"
    keeps_time = True  # each lane holds a query to guards.TIMEOUT, and knows when one runs on past it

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
        # read once here: a graph binds its prefixes on first use, and two lanes read it at once
        self.namespaces = dict(graph.namespaces())
        self.rules_lane = _Lane("rules")  # sections_for_topic, follow_references, section_text
        self.sparql_lane = _Lane("sparql")  # the free-form tool

    def _query(self, text: str):
        return self.graph.query(text, initNs=self.namespaces)

    def _read(self, text: str, kind: str) -> list[dict]:
        """An ASK's answer as one row, or the rows (a SELECT's) or triples, read up to one more than the row limit."""
        result: Any = self._query(text)
        if kind == "ASK":
            return [{"boolean": bool(result.askAnswer)}]
        rows: list[dict] = []
        if kind == "SELECT":
            names = [str(v) for v in result.vars]
            for row in result:
                rows.append({n: _plain(row[n]) if row[n] is not None else None for n in names})
                if len(rows) > guards.MAX_ROWS:
                    break
            return rows
        for s, p, o in result:
            rows.append({"subject": _plain(s), "predicate": _plain(p), "object": _plain(o)})
            if len(rows) > guards.MAX_ROWS:
                break
        return rows

    def select(self, query: str, bindings: Bindings = None) -> list[dict]:
        """A fixed query's rows: its own LIMIT decides how many, up to one more than the row limit."""
        return self.rules_lane.run(self._read, bound(query, bindings), "SELECT")

    def run(self, query: str) -> dict[str, Any]:
        text, kind = checked(query)
        return _answer(self.sparql_lane.run(self._read, text, kind), kind, clamped=text != query)


class GraphDBRules:
    """GraphDB as the read-only user `phmsa-reader`. The server holds a call to it to `guards.TIMEOUT` seconds in all."""

    store = "graphdb"
    keeps_time = False  # a socket timeout bounds each read, not the whole answer

    def __init__(self, build_id: str = "unknown"):
        self.build_id = build_id

    def select(self, query: str, bindings: Bindings = None) -> list[dict]:
        """A fixed query's rows: its own LIMIT decides how many, up to one more than the row limit."""
        from phmsa_kg.load.graphdb import select_as_reader

        return select_as_reader(bound(query, bindings))["rows"][: guards.MAX_ROWS + 1]

    def run(self, query: str) -> dict[str, Any]:
        from phmsa_kg.load.graphdb import select_as_reader

        text, kind = checked(query, graphdb=True)
        return _answer(select_as_reader(text, timeout=guards.TIMEOUT)["rows"], kind, clamped=text != query)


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
