import json
import urllib.error
import urllib.request

import pytest

from phmsa_kg import build as build_module
from phmsa_kg import config
from phmsa_kg.build import build_slice
from phmsa_kg.load.graphdb import READER, load_graphdb, setup_graphdb
from phmsa_kg.snapshot.verify import load_snapshot


@pytest.fixture
def built_tiny(tmp_path, monkeypatch, tiny_facts_with_cases):
    monkeypatch.setattr(config, "LINK_BASELINES", tmp_path / "none.json")
    monkeypatch.setattr(build_module, "verify_snapshot", lambda data_dir, sources: load_snapshot())
    monkeypatch.setattr(build_module, "read_narratives", lambda *args: {})  # no raw file is read
    monkeypatch.setattr(build_module, "build_facts", lambda *args, **kwargs: tiny_facts_with_cases)
    monkeypatch.setattr(build_module, "_load_neo4j", lambda *args: (True, "loaded (stand-in)"))  # not the shared database
    return tmp_path


def test_build_skips_graphdb_without_a_license(monkeypatch, built_tiny):
    monkeypatch.setattr(config, "GRAPHDB_LICENSE", built_tiny / "missing.license")
    result = build_slice(build_dir=built_tiny / "build")
    assert result.graphdb_message == "GraphDB skipped: no license key at secrets/graphdb.license"
    assert (result.out_dir / "graphs.json").exists()  # the build itself is unaffected


def test_a_build_without_neo4j_does_not_touch_graphdb(built_tiny):
    assert build_slice(build_dir=built_tiny / "build", load_neo4j=False).graphdb_message == ""


@pytest.mark.graphdb
def test_setup_twice_then_reader_cannot_write(graphdb):
    setup_graphdb()
    setup_graphdb()
    url, _, password = config.graphdb_settings()
    from phmsa_kg.load.graphdb import _auth

    request = urllib.request.Request(
        f"{url}/repositories/{config.GRAPHDB_REPOSITORY}/statements", method="POST",
        data=b"INSERT DATA { <urn:a> <urn:b> <urn:c> }",
        headers={"Content-Type": "application/sparql-update", **_auth(READER, password)})
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(request)
    assert refused.value.code in (401, 403)


@pytest.mark.graphdb
def test_graphdb_counts_match_the_build(graphdb, built_tiny):
    out_dir = build_slice(build_dir=built_tiny / "build").out_dir
    loaded = load_graphdb(out_dir)
    graphs = json.loads((out_dir / "graphs.json").read_text())
    assert loaded == {info["iri"]: info["triples"] for info in graphs.values() if info["graphdb"]}


def test_binding_leaves_longer_variables_alone():
    from phmsa_kg.load.graphdb import bind_incident

    query = "SELECT ?incident ?incidentDate WHERE { ?incident kg:date ?incidentDate . }"
    bound = bind_incident(query, "hl/20100181")
    assert bound.startswith("SELECT <") and "?incidentDate" in bound and "?incident " not in bound
    assert bound.count("?incidentDate") == 2 and bound.count("<") == 2  # both ?incidentDate stay, ?incident goes


def test_unmarked_tests_never_reach_graphdb():
    assert config.GRAPHDB_LICENSE != config.ROOT / "secrets" / "graphdb.license"
    assert not config.GRAPHDB_LICENSE.exists()


def test_mcp_answers_counts_a_streaming_endpoint_that_wants_its_accept_header(monkeypatch):
    # GraphDB's /mcp speaks MCP over a stream: a bare GET gets "400 Invalid Accept header. Expected TEXT_EVENT_STREAM"
    import io

    from phmsa_kg.load import graphdb

    def refuse(body: bytes, code: int = 400):
        def request(*args, **kwargs):
            raise urllib.error.HTTPError("http://127.0.0.1:7200/mcp", code, "Bad Request", {}, io.BytesIO(body))
        return request

    monkeypatch.setattr(graphdb, "_request", refuse(b"Invalid Accept header. Expected TEXT_EVENT_STREAM"))
    assert graphdb.mcp_answers()
    monkeypatch.setattr(graphdb, "_request", refuse(b"no such resource", 404))
    assert not graphdb.mcp_answers()
    monkeypatch.setattr(graphdb, "_request", refuse(b"bad request"))
    assert not graphdb.mcp_answers()
