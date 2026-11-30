"""The rules graph in GraphDB: loaded from a build's N-Triples files, and read through a read-only user.

GraphDB needs a license key (secrets/graphdb.license). Without one nothing here runs, and rdflib answers the SPARQL
questions from the build's files.
"""

from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from phmsa_kg import config

READER = "phmsa-reader"


class GraphDBError(Exception):
    """GraphDB answered with an error status."""


def graphdb_unavailable() -> str | None:
    """None when GraphDB can be used, or why it can't."""
    if not config.GRAPHDB_LICENSE.exists():
        return "no license key at secrets/graphdb.license"
    try:
        _request("GET", "/rest/repositories", user=None)
    except urllib.error.HTTPError:
        return None  # it answered (with 401, security is on): it's reachable
    except OSError:
        return f"GraphDB isn't reachable at {config.GRAPHDB_URL}"
    return None


def _auth(user: str | None, password: str) -> dict[str, str]:
    if user is None:
        return {}
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


def _request(method: str, path: str, body: bytes | None = None, content_type: str | None = None,
             accept: str | None = None, user: str | None = "admin", password: str | None = None,
             timeout: float = 600) -> tuple[int, bytes]:
    url, admin_password, reader_password = config.graphdb_settings()
    if password is None:
        password = reader_password if user == READER else admin_password
    headers = _auth(user, password)
    if content_type:
        headers["Content-Type"] = content_type
    if accept:
        headers["Accept"] = accept
    request = urllib.request.Request(url + path, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        if exc.code >= 500:
            raise GraphDBError(f"{method} {path}: {exc.code} {exc.read().decode(errors='replace')[:300]}") from exc
        raise


def _json(method: str, path: str, payload: object, user: str | None = "admin", password: str | None = None) -> bytes:
    return _request(method, path, json.dumps(payload).encode(), "application/json", user=user, password=password)[1]


def _multipart(name: str, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: text/turtle\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def setup_graphdb() -> None:
    """Security on, the admin password set, the repository created if it is missing, and a user that can only read it.
    Safe to run again."""
    _, admin_password, reader_password = config.graphdb_settings()
    if not admin_password or not reader_password:
        raise GraphDBError("set GRAPHDB_ADMIN_PASSWORD and GRAPHDB_READER_PASSWORD in .env first")
    try:
        enabled = json.loads(_request("GET", "/rest/security", user=None, accept="application/json")[1])
    except urllib.error.HTTPError as exc:
        if exc.code != 401:
            raise
        enabled = True
    if not enabled:  # a new GraphDB lets every request through and still has the admin password `root`:
        # set the password before security is on, or the next admin request is refused
        _json("PATCH", "/rest/security/users/admin", {"password": admin_password}, user=None)
        _json("POST", "/rest/security", True, user=None)
    else:
        try:
            _request("GET", "/rest/repositories", user="admin")
        except urllib.error.HTTPError as exc:  # security went on before the password was set: it is still `root`
            if exc.code != 401:
                raise
            _json("PATCH", "/rest/security/users/admin", {"password": admin_password}, password="root")
    repositories = json.loads(_request("GET", "/rest/repositories", accept="application/json")[1])
    if config.GRAPHDB_REPOSITORY not in {r["id"] for r in repositories}:
        body, content_type = _multipart("config", "repository.ttl", config.GRAPHDB_REPOSITORY_FILE.read_bytes())
        _request("POST", "/rest/repositories", body, content_type)
    user = {"password": reader_password, "grantedAuthorities": [f"READ_REPO_{config.GRAPHDB_REPOSITORY}"]}
    try:
        _json("POST", f"/rest/security/users/{READER}", user)
    except urllib.error.HTTPError as exc:
        if exc.code not in (400, 409):
            raise
        _json("PUT", f"/rest/security/users/{READER}", user)


def _sparql(query: str, user: str = "admin") -> list[dict]:
    path = f"/repositories/{config.GRAPHDB_REPOSITORY}"
    _, raw = _request("POST", path, urllib.parse.urlencode({"query": query}).encode(),
                      "application/x-www-form-urlencoded", "application/sparql-results+json", user=user)
    return json.loads(raw)["results"]["bindings"]


def select_as_reader(query: str, timeout: float = 10) -> dict:
    """A SPARQL query (SELECT, ASK, CONSTRUCT or DESCRIBE) run as the read-only user. Returns `{"rows": [...]}`: a
    SELECT's rows as plain values, an ASK's `[{"boolean": ...}]`, and a CONSTRUCT's or DESCRIBE's triples as
    subject, predicate and object. The reader can't write, so even an update sent here is refused by GraphDB."""
    path = f"/repositories/{config.GRAPHDB_REPOSITORY}"
    body = urllib.parse.urlencode({"query": query}).encode()
    form = "application/x-www-form-urlencoded"
    _, raw = _request("POST", path, body, form, "application/sparql-results+json, application/n-triples;q=0.5",
                      user=READER, timeout=timeout)
    text = raw.decode()
    if text.lstrip().startswith("{"):
        data = json.loads(text)
        if "boolean" in data:
            return {"rows": [{"boolean": bool(data["boolean"])}]}
        return {"rows": [{name: _value(cell) for name, cell in row.items()} for row in data["results"]["bindings"]]}
    from rdflib import Graph

    graph = Graph().parse(data=text, format="nt")
    return {"rows": [{"subject": str(s), "predicate": str(p), "object": str(o)} for s, p, o in graph]}


def load_graphdb(build_dir: Path) -> dict[str, int]:
    """Replace the repository's contents with every graph of the build that `graphs.json` flags for GraphDB. Returns
    the loaded (explicit) statement count per graph IRI, read back."""
    build_dir = Path(build_dir)
    graphs = json.loads((build_dir / "graphs.json").read_text())
    _request("DELETE", f"/repositories/{config.GRAPHDB_REPOSITORY}/statements")
    loaded: dict[str, int] = {}
    for info in graphs.values():
        if not info["graphdb"]:
            continue
        path = f"/repositories/{config.GRAPHDB_REPOSITORY}/rdf-graphs/service?" + urllib.parse.urlencode(
            {"graph": info["iri"]})
        _request("PUT", path, (build_dir / info["file"]).read_bytes(), "application/n-triples")
        # inferred statements carry no graph, so a named graph holds only what was loaded (a FROM clause here would
        # empty the dataset's named graphs, and the count would be 0)
        rows = _sparql(f"SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH <{info['iri']}> {{ ?s ?p ?o }} }}")
        loaded[info["iri"]] = int(rows[0]["n"]["value"])
    return loaded


def mcp_answers() -> bool:
    """Whether GraphDB's `GET /mcp` endpoint answers (plan 2a Q3). It speaks MCP over a stream, so a bare GET gets a
    400 asking for an event-stream Accept header: that, too, means it's there."""
    try:
        _request("GET", "/mcp")
    except urllib.error.HTTPError as exc:
        if exc.code == 400:
            return b"accept" in exc.read().lower()  # wants the streaming transport's Accept header
        return exc.code < 400 or exc.code in (401, 405, 406)  # it's there, but wants auth or a different request
    except OSError:
        return False
    return True


def bind_incident(query: str, incident: str) -> str:
    """The query with the variable `?incident` (not `?incidentDate` and the like) replaced by the incident's IRI.
    `incident` is `hl/20100181`."""
    from rdflib import URIRef

    from phmsa_kg.ids import incident_iri

    iri = f"<{URIRef(incident_iri(*incident.split('/')))}>"
    return re.sub(r"\?incident\b", lambda _: iri, query)


def ask_graphdb(cq: str, incident: str | None = None) -> list[dict]:
    """The competency question's SPARQL, run over HTTP as the read-only user. Rows keyed by variable name."""
    query = (config.QUERIES_DIR / f"{cq}.sparql").read_text()
    if incident:  # the query leaves ?incident free: bind it as rdflib's initBindings does
        query = bind_incident(query, incident)
    return [{name: _value(cell) for name, cell in row.items()} for row in _sparql(query, user=READER)]


def _value(cell: dict):
    from rdflib import Literal

    if cell["type"] == "uri":
        return cell["value"]
    return Literal(cell["value"], datatype=cell.get("datatype")).toPython()
