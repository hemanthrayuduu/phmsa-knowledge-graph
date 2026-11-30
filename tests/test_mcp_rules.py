"""The rules, significance, record and SPARQL tools of the domain server, over rdflib and a stand-in driver."""

import json
import re
import socket
import threading
import time
from datetime import date, timedelta

import pytest
from rdflib import XSD, Graph, Literal, URIRef
from rdflib.namespace import RDF, RDFS
from rdflib.plugins.sparql import algebra
from rdflib.plugins.sparql.parser import parseQuery
from test_mcp_server import ReadDriver, call, list_tools, text_of

from phmsa_kg import config
from phmsa_kg.embed import StubEmbedder
from phmsa_kg.facts.models import FactSet, Section, SectionVersion
from phmsa_kg.facts.rdf import graph_name, to_graph
from phmsa_kg.ids import incident_iri, operator_iri, section_iri, version_iri
from phmsa_kg.load import graphdb as graphdb_module
from phmsa_kg.mcp_server import guards, record_tools, rules, rules_tools
from phmsa_kg.mcp_server.rules import GraphDBRules, RdflibRules, RulesError, bound, checked, values_clause
from phmsa_kg.mcp_server.rules_tools import SECTIONS_BY_TOPIC
from phmsa_kg.mcp_server.server import build_server

KG = config.ONT
RULE_TOOLS = {"sections_for_topic", "follow_references", "section_text"}


def kg(name: str) -> URIRef:
    return URIRef(KG + name)


def section(g: Graph, number: str, title: str, subpart_title: str | None = None, complete: bool = True,
            amended: tuple[date, ...] = (), refers: tuple[str, ...] = ()) -> None:
    s = URIRef(section_iri(number))
    g.add((s, RDF.type, kg("Section")))
    g.add((s, kg("sectionNumber"), Literal(number)))
    g.add((s, RDFS.label, Literal(title)))
    g.add((s, kg("part"), Literal(int(number.split(".")[0]), datatype=XSD.integer)))
    if subpart_title:
        g.add((s, kg("subpartTitle"), Literal(subpart_title)))
    g.add((s, kg("amendmentsComplete"), Literal(complete)))
    for day in amended:
        g.add((s, kg("amendedOn"), Literal(day, datatype=XSD.date)))
    for target in refers:
        g.add((s, kg("refersTo"), URIRef(section_iri(target))))


def wording(g: Graph, number: str, start: date, until: date | None, text: str, removed: bool = False) -> None:
    v = URIRef(version_iri(number, start))
    g.add((v, RDF.type, kg("SectionVersion")))
    g.add((v, kg("versionOf"), URIRef(section_iri(number))))
    g.add((v, kg("inForceFrom"), Literal(start, datatype=XSD.date)))
    if until:
        g.add((v, kg("inForceUntil"), Literal(until, datatype=XSD.date)))
    g.add((v, kg("substantive"), Literal(True)))
    g.add((v, kg("removed"), Literal(removed)))
    g.add((v, kg("text"), Literal(text)))


@pytest.fixture
def tiny_rules():
    g = Graph()
    section(g, "195.452", "Pipeline integrity management in high consequence areas.", "Subpart F Operation and Maintenance",
            refers=("195.402", "195.450"))
    section(g, "195.402", "Procedural manual for operations, maintenance, and emergencies.", refers=("195.450",))
    section(g, "195.450", "Definitions.")
    section(g, "195.100", "Scope.", complete=False)
    wording(g, "195.452", date(2016, 12, 19), date(2020, 1, 1), "The old integrity wording.")
    wording(g, "195.452", date(2020, 1, 1), None, "The current integrity wording.")
    wording(g, "195.402", date(2016, 12, 19), None, "The manual wording.")
    wording(g, "195.100", date(2016, 12, 19), None, "The scope wording.")
    return RdflibRules(graph=g, build_id="b-test")


def tools_call(store, name, arguments):
    return call(build_server(ReadDriver(), rules=store), name, arguments)


def test_the_server_lists_the_new_tools_with_strict_schemas():
    tools = {t.name: t for t in list_tools(build_server(ReadDriver()))}

    for name in RULE_TOOLS | {"check_significance", "narrative_evidence", "search_narratives", "describe_record",
                              "sparql"}:
        schema = tools[name].input_schema
        assert schema["additionalProperties"] is False and tools[name].description, name
    assert set(tools["sparql"].input_schema["required"]) == {"query"}


def test_rules_tools_on_tiny_facts(tiny_rules):
    found = tools_call(tiny_rules, "sections_for_topic", {"topic": "INTEGRITY"}).structured_content
    assert found["values"]["store"] == "rdflib" and found["build_id"] == "b-test"
    (hit,) = found["values"]["sections"]
    assert hit["number"] == "195.452" and hit["excerpt"] == "The current integrity wording."
    assert tools_call(tiny_rules, "sections_for_topic", {"topic": "operation and maintenance"}
                      ).structured_content["values"]["sections"][0]["number"] == "195.452"  # by subpart title
    assert tools_call(tiny_rules, "sections_for_topic", {"topic": "integrity", "part": 192}
                      ).structured_content["values"]["found"] is False
    assert tools_call(tiny_rules, "sections_for_topic", {"topic": "integrity"}).structured_content[
        "values"]["vector_search"] == "no vector index"

    chain = tools_call(tiny_rules, "follow_references", {"section": "§ 195.452(h)", "depth": 2}).structured_content
    edges = [(e["from"], e["to"], e["depth"]) for e in chain["values"]["references"]]
    assert edges == [("195.452", "195.402", 1), ("195.452", "195.450", 1), ("195.402", "195.450", 2)]
    shallow = tools_call(tiny_rules, "follow_references", {"section": "195.452", "depth": 9}).structured_content
    assert shallow["arguments"]["depth"] == 3  # the depth is capped

    now = tools_call(tiny_rules, "section_text", {"section": "195.452", "on": "2021-05-01"}).structured_content["values"]
    assert now["wording"] == "The current integrity wording." and now["wording_may_differ"] is False
    assert now["version_from"] == "2020-01-01" and len(now["versions"]) == 2
    then = tools_call(tiny_rules, "section_text", {"section": "195.452", "on": "2019-05-01"}).structured_content["values"]
    assert then["wording"] == "The old integrity wording."
    # before the eCFR's history: the oldest wording only when nothing amended the section in the year before
    early = tools_call(tiny_rules, "section_text", {"section": "195.402", "on": "2015-01-01"}).structured_content["values"]
    assert early["wording"] == "The manual wording."
    amended = RdflibRules(graph=_amended(tiny_rules.graph), build_id="b")
    flagged = tools_call(amended, "section_text", {"section": "195.402", "on": "2015-01-01"}).structured_content["values"]
    assert flagged["wording_may_differ"] is True and "wording" not in flagged
    # an incomplete amendment record: no wording before the history, though the section has one
    partial = tools_call(tiny_rules, "section_text", {"section": "195.100", "on": "2015-01-01"}).structured_content["values"]
    assert partial["wording_may_differ"] is True and "wording" not in partial
    missing = tools_call(tiny_rules, "section_text", {"section": "195.999"}).structured_content["values"]
    assert missing["found"] is False


def _amended(graph: Graph) -> Graph:
    g = Graph()
    for triple in graph:
        g.add(triple)
    g.add((URIRef(section_iri("195.402")), kg("amendedOn"), Literal(date(2016, 6, 1), datatype=XSD.date)))
    return g


def test_the_rules_tools_say_when_there_is_no_store():
    result = call(build_server(ReadDriver()), "sections_for_topic", {"topic": "integrity"})

    assert result.is_error and "no rules store" in text_of(result)


def test_bindings_are_values_clauses_not_text(tiny_rules):
    hostile = 'x" . } ?s ?p ?o . { FILTER("'
    clause = values_clause({"topic": hostile, "part": None, "section": URIRef(section_iri("195.452"))})

    assert clause.startswith("VALUES (?topic ?part ?section) {") and "UNDEF" in clause
    assert '\\"' in clause and "<" + section_iri("195.452") + ">" in clause
    query = bound(SECTIONS_BY_TOPIC, {"topic": hostile, "part": None})
    assert query.count("VALUES") == 1 and hostile not in query
    assert tiny_rules.select(SECTIONS_BY_TOPIC, {"topic": hostile, "part": None}) == []  # a literal that matches nothing
    with pytest.raises(Exception, match="valid URI"):  # rdflib raises a bare Exception for it
        values_clause({"section": URIRef("http://x/a> } DROP")})  # an IRI with a character no IRI holds
    with pytest.raises(RulesError):
        bound("SELECT * WHERE { ?s ?p ?o }", {"topic": "x"})  # nowhere for it to go


def test_sparql_refuses_updates_and_adds_a_limit(tiny_rules):
    for update in ("DELETE WHERE { ?s ?p ?o }", "INSERT DATA { <http://x/a> <http://x/b> <http://x/c> }",
                   "CLEAR ALL", "SELECT * WHERE {", "select * where { ?s ?p ?o } ; drop all", "nonsense"):
        result = tools_call(tiny_rules, "sparql", {"query": update})
        assert result.is_error, update
    assert len(tiny_rules.graph) > 0  # nothing was changed

    text, kind = checked("SELECT ?s WHERE { ?s ?p ?o }")
    assert kind == "SELECT" and text.endswith("LIMIT 50")
    assert checked("SELECT ?s WHERE { ?s ?p ?o } LIMIT 3")[0].count("LIMIT") == 1
    assert checked("ASK { ?s ?p ?o }") == ("ASK { ?s ?p ?o }", "ASK")  # a keyword in a comment or a string isn't a form
    assert checked("# DELETE\nSELECT ?s WHERE { ?s ?p 'INSERT' }")[1] == "SELECT"
    assert checked("CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }")[1] == "CONSTRUCT"
    assert checked("DESCRIBE <http://x/a>")[1] == "DESCRIBE"

    count = tools_call(tiny_rules, "sparql", {"query": f"SELECT ?s WHERE {{ ?s a <{KG}Section> }}"}).structured_content
    assert count["values"]["kind"] == "SELECT" and len(count["values"]["rows"]) == 4
    assert tools_call(tiny_rules, "sparql", {"query": f"ASK {{ ?s a <{KG}Section> }}"}
                      ).structured_content["values"]["rows"] == [{"boolean": True}]
    for n in range(30):  # more than the row limit
        section(tiny_rules.graph, f"192.{n}", f"Filler {n}.")
    many = tools_call(tiny_rules, "sparql", {"query": "SELECT * WHERE { ?s ?p ?o } LIMIT 500"}).structured_content
    assert len(many["values"]["rows"]) == guards.MAX_ROWS and many["values"]["truncated"] is True


def test_a_slow_sparql_query_returns_an_error_result(tiny_rules, monkeypatch):
    monkeypatch.setattr(guards, "TIMEOUT", 0.2)
    release = threading.Event()
    original = tiny_rules._query
    started = []

    def slow(text):
        started.append(text)
        release.wait(5)
        return original(text)

    monkeypatch.setattr(tiny_rules, "_query", slow)
    first = tools_call(tiny_rules, "sparql", {"query": "SELECT * WHERE { ?s ?p ?o }"})
    assert first.is_error and "longer than" in text_of(first)
    again = tools_call(tiny_rules, "sparql", {"query": "SELECT * WHERE { ?s ?p ?o }"})  # the first is still running
    assert again.is_error and "still running" in text_of(again) and len(started) == 1
    release.set()
    deadline = time.time() + 5
    while not tiny_rules.sparql_lane.overdue.done() and time.time() < deadline:
        time.sleep(0.05)
    monkeypatch.setattr(guards, "TIMEOUT", 10)
    ok = tools_call(tiny_rules, "sparql", {"query": "SELECT * WHERE { ?s ?p ?o } LIMIT 1"})
    assert not ok.is_error


def test_open_rules_falls_back_to_rdflib_and_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "GRAPHDB_LICENSE", tmp_path / "none.license")
    out = tmp_path / "all-1"
    (out / "graphs").mkdir(parents=True)
    graphs = {}
    for name in rules.RULES_GRAPHS:
        (out / "graphs" / f"{name}.nt").write_text("")
        graphs[name] = {"file": f"graphs/{name}.nt"}
    (out / "graphs.json").write_text(json.dumps(graphs))
    (out / "build.json").write_text(json.dumps({"build_id": "all-1"}))
    (tmp_path / "latest.txt").write_text("all-1")

    store = rules.open_rules(tmp_path)

    assert store.store == "rdflib" and store.build_id == "all-1"
    assert rules.open_rules(tmp_path / "empty") is None


def test_check_significance_never_reads_the_flag():
    assert "phmsa" not in record_tools.SIGNIFICANCE.lower() and "flag" not in record_tools.SIGNIFICANCE.lower()
    iri = incident_iri("hl", "20100181")
    row = {"iri": iri, "date": "2010-03-01", "significant": True, "reasons": ["cost over $50,000 (1984 dollars)"],
           "system": "hl", "state": "TX", "fatalities": 0, "injuries": 0, "cost_1984": 90000.0, "barrels": 3.0,
           "hvl": False, "fire": False, "explosion": False, "phmsa_significant_flag": False}
    driver = ReadDriver({record_tools.SIGNIFICANCE: [row]})

    item = call(build_server(driver), "check_significance", {"incident": "hl/20100181"}).structured_content

    assert item["values"]["significant"] is True and item["values"]["criteria"] == row["reasons"]  # not PHMSA's False
    assert item["values"]["facts"]["cost_1984"] == 90000.0 and item["sources"] == [iri]
    assert "phmsa_significant_flag" not in json.dumps(item) and "SIGNIFICANT" not in json.dumps(item)
    assert all("phmsa_significant" not in query.lower() for query, _ in driver.asked)
    assert driver.asked[0][1] == {"iri": iri}
    missing = call(build_server(ReadDriver()), "check_significance", {"incident": "hl/1"}).structured_content
    assert missing["values"] == {"found": False}


def test_describe_record_returns_allow_listed_properties_only():
    for kind, (label, names, dates) in record_tools.ALLOWED.items():
        query = record_tools.describe_query(kind)
        assert f"(n:{label} " in query and "phmsa" not in query.lower() and "n.text" not in query
        for name in names:
            assert f"n.{name}" in query
        assert "embedding" not in query
    assert "phmsa_significant_flag" not in {n for _, names, _ in record_tools.ALLOWED.values() for n in names}
    iri = incident_iri("hl", "20100181")
    query = record_tools.describe_query("incident")
    driver = ReadDriver({query: [{"iri": iri, "system": "hl", "state": "TX", "significant": True, "date": "2010-03-01",
                                  "material": None, "phmsa_significant_flag": False, "secret": "x"}]})

    item = call(build_server(driver), "describe_record", {"iri": iri}).structured_content

    assert item["values"]["kind"] == "incident" and item["sources"] == [iri]
    assert item["values"]["properties"] == {"system": "hl", "state": "TX", "significant": True, "date": "2010-03-01"}
    assert "phmsa_significant_flag" not in json.dumps(item) and "secret" not in json.dumps(item)
    # the query, not the row, decides what leaves: every column the query returns is in the allow-list
    columns = {c.split(" AS ")[-1].strip() for c in query.split("RETURN ")[1].split(",")} - {"iri"}
    assert columns == set(record_tools.ALLOWED["incident"][1])
    assert call(build_server(ReadDriver()), "describe_record", {"iri": "http://example.org/x"}).is_error
    assert operator_iri(7) and record_tools.kind_of(operator_iri(7)) == "operator"
    assert record_tools.kind_of(f"{config.ID}case/3-2020-5001/violation/195.452-h") == "violation"
    assert record_tools.kind_of(section_iri("195.452")) == "section"


@pytest.mark.graphdb
def test_rules_tools_agree_on_both_stores(graphdb):
    from phmsa_kg.load.graphdb import load_graphdb
    from phmsa_kg.mcp_server.rules import GraphDBRules, latest_dir

    try:
        out_dir = latest_dir()
    except FileNotFoundError:
        pytest.skip("no build to load")
    load_graphdb(out_dir)
    local = RdflibRules()
    remote = GraphDBRules(local.build_id)
    asks = (("sections_for_topic", {"topic": "integrity"}), ("follow_references", {"section": "195.452", "depth": 2}),
            ("section_text", {"section": "195.452", "on": "2021-05-01"}))
    for name, arguments in asks:
        mine = tools_call(local, name, arguments).structured_content["values"]
        theirs = tools_call(remote, name, arguments).structured_content["values"]
        assert mine.pop("store") == "rdflib" and theirs.pop("store") == "graphdb"
        assert mine == theirs, name



@pytest.mark.graphdb
def test_cq1_parity(graphdb):
    """CQ1, Part 195 Subpart H and its cross-references, gives the same rows from GraphDB as from rdflib."""
    from phmsa_kg.load.graphdb import load_graphdb
    from phmsa_kg.mcp_server.rules import GraphDBRules, latest_dir

    try:
        out_dir = latest_dir()
    except FileNotFoundError:
        pytest.skip("no build to load")
    load_graphdb(out_dir)
    query = (config.QUERIES_DIR / "cq1.sparql").read_text()
    local = RdflibRules()

    def rows(found: list[dict]) -> list[tuple]:  # an unbound OPTIONAL is None in rdflib and absent from GraphDB's rows
        return sorted(tuple(sorted((name, str(value)) for name, value in row.items() if value is not None))
                      for row in found)

    found = local.select(query)
    mine, theirs = rows(found), rows(GraphDBRules(local.build_id).select(query))
    assert mine == theirs
    # 22 sections and 33 cross-references, as phmsa-kg verify's CQ1 check counts them in the regulation's XML
    assert len({row["number"] for row in found}) == 22 and sum(row.get("refers_to") is not None for row in found) == 33

# The SPARQL sandbox: what the free-form tool refuses, and the limits it keeps (fix round 1 of Task 6).

PREFIX = f"PREFIX kg: <{KG}>\n"


def top_limit(text: str):
    """The top-level LIMIT of a query as rdflib's algebra reads it, or None."""
    root = algebra.translateQuery(parseQuery(text)).algebra.p
    return root.length if root is not None and root.name == "Slice" else None


@pytest.fixture
def no_network(monkeypatch):
    """Every attempt to open an internet socket or look up a host is recorded, then fails."""
    tried: list = []
    real = socket.socket

    class Guarded(real):
        def __init__(self, family=-1, type=-1, proto=-1, fileno=None):
            if fileno is None and family in (-1, socket.AF_INET, socket.AF_INET6):
                tried.append(("socket", family))
                raise OSError("this test allows no network")
            super().__init__(family, type, proto, fileno)

    def lookup(*args, **kwargs):
        tried.append(("getaddrinfo", args[:2]))
        raise OSError("this test allows no network")

    monkeypatch.setattr(socket, "socket", Guarded)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    return tried


@pytest.fixture
def graphdb_stand_in(monkeypatch):
    """A GraphDB rules store whose reader records each query it is sent and answers one row."""
    sent: list[str] = []

    def answer(query, timeout=10):
        sent.append(query)
        return {"rows": [{"s": "http://x/a"}]}

    monkeypatch.setattr(graphdb_module, "select_as_reader", answer)
    return GraphDBRules("b-graphdb"), sent


def test_sparql_refuses_service_and_opens_no_socket(tiny_rules, no_network):
    remote = "<http://127.0.0.1:9/sparql>"
    for query in (f"SELECT * WHERE {{ SERVICE {remote} {{ ?s ?p ?o }} }}",
                  f"SELECT * WHERE {{ SERVICE SILENT {remote} {{ ?s ?p ?o }} }}",
                  f"select * where {{ service {remote} {{ ?s ?p ?o }} }}",
                  f"SELECT * WHERE {{ \\u0053ERVICE {remote} {{ ?s ?p ?o }} }}",  # an escape the parser expands
                  f"SELECT * WHERE {{ ?s ?p ?o FILTER EXISTS {{ SERVICE {remote} {{ ?s ?p ?o }} }} }}",
                  f"SELECT * WHERE {{ {{ SELECT ?s WHERE {{ OPTIONAL {{ SERVICE {remote} {{ ?s ?p ?o }} }} }} }} }}",
                  f"CONSTRUCT {{ ?s ?p ?o }} WHERE {{ SERVICE {remote} {{ ?s ?p ?o }} }}"):
        result = tools_call(tiny_rules, "sparql", {"query": query})
        assert result.is_error and "SERVICE" in text_of(result), query
    for query in ("SELECT * FROM <http://127.0.0.1:9/g.ttl> WHERE { ?s ?p ?o }",
                  "SELECT * FROM NAMED <file:///etc/hosts> WHERE { GRAPH ?g { ?s ?p ?o } }",
                  "SELECT * FROM <urn:x> WHERE { ?s ?p ?o }"):
        result = tools_call(tiny_rules, "sparql", {"query": query})
        assert result.is_error and "FROM" in text_of(result), query
    assert no_network == []  # nothing was looked up, and no socket was opened
    # the word in a string, an IRI, a comment or a name is no call: the rule graphs name service lines
    for query in ('SELECT ?s WHERE { ?s ?p "the SERVICE manual" }', "SELECT ?service WHERE { ?service ?p ?o }",
                  f"SELECT ?p WHERE {{ <{section_iri('192.3')}/service-line> ?p ?o }} # service lines",
                  "PREFIX t: <urn:x:> SELECT ?o WHERE { t:branched-service-line ?p ?o }"):
        assert checked(query)[1] == "SELECT", query
    with pytest.raises(RulesError, match="SERVICE"):  # the keyword after a full stop is still the keyword
        checked(f"SELECT * WHERE {{ ?s ?p ?o .SERVICE {remote} {{ ?s ?p ?o }} }}")


def test_sparql_refuses_unbounded_property_paths():
    for path in ("kg:refersTo*", "kg:refersTo+", "!kg:refersTo", "!(kg:refersTo|^kg:part)", "(kg:refersTo/kg:part)+",
                 "^kg:refersTo*", "kg:part|kg:refersTo+"):
        query = f"{PREFIX}SELECT ?o WHERE {{ ?s {path} ?o }}"
        with pytest.raises(RulesError, match="path"):
            checked(query)
    with pytest.raises(RulesError, match="path"):  # inside a filter's pattern, and a subquery
        checked(f"{PREFIX}SELECT ?s WHERE {{ ?s ?p ?o FILTER EXISTS {{ ?s kg:refersTo+ ?x }} }}")
    with pytest.raises(RulesError, match="path"):
        checked(f"{PREFIX}SELECT ?s WHERE {{ {{ SELECT ?s WHERE {{ ?s kg:refersTo* ?x }} }} }}")
    for path in ("kg:refersTo?", "kg:refersTo/kg:refersTo", "kg:refersTo|kg:part", "^kg:refersTo"):  # bounded
        assert checked(f"{PREFIX}SELECT ?o WHERE {{ ?s {path} ?o }}")[1] == "SELECT", path


def test_a_stuck_free_form_query_never_blocks_the_rule_tools(tiny_rules, monkeypatch):
    monkeypatch.setattr(guards, "TIMEOUT", 0.2)
    release = threading.Event()
    original = tiny_rules._query

    def query(text):  # only the free-form query hangs
        if "?stuck" in text:
            release.wait(5)
        return original(text)

    monkeypatch.setattr(tiny_rules, "_query", query)
    try:
        stuck = tools_call(tiny_rules, "sparql", {"query": "SELECT ?stuck WHERE { ?stuck ?p ?o }"})
        assert stuck.is_error and "longer than" in text_of(stuck)
        again = tools_call(tiny_rules, "sparql", {"query": "SELECT ?s WHERE { ?s ?p ?o }"})
        assert again.is_error and "still running" in text_of(again)
        monkeypatch.setattr(guards, "TIMEOUT", 10)
        wording = tools_call(tiny_rules, "section_text", {"section": "195.452", "on": "2021-05-01"})
        assert not wording.is_error, text_of(wording)
        assert wording.structured_content["values"]["wording"] == "The current integrity wording."
        assert not tools_call(tiny_rules, "follow_references", {"section": "195.452"}).is_error
        assert not tools_call(tiny_rules, "sections_for_topic", {"topic": "integrity"}).is_error
    finally:
        release.set()


def test_sparql_clamps_the_top_level_limit():
    text, kind = checked("SELECT ?s WHERE { ?s ?p ?o } LIMIT 10000000")
    assert kind == "SELECT" and "10000000" not in text and top_limit(text) == 50
    text = checked("SELECT ?s WHERE { ?s ?p ?o } ORDER BY ?s LIMIT 99 OFFSET 2")[0]
    root = algebra.translateQuery(parseQuery(text)).algebra.p
    assert root.length == 50 and root.start == 2
    assert top_limit(checked("CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o } limit 70")[0]) == 50
    assert checked("SELECT ?s WHERE { ?s ?p ?o } LIMIT 7")[0] == "SELECT ?s WHERE { ?s ?p ?o } LIMIT 7"  # kept
    # a string that reads like a LIMIT is data: only the query's own LIMIT changes
    text = checked('SELECT ?s WHERE { ?s ?p "LIMIT 1000" } # LIMIT 900\nLIMIT 70')[0]
    assert '"LIMIT 1000"' in text and top_limit(text) == 50
    assert checked("DESCRIBE <http://x/a>")[0] == "DESCRIBE <http://x/a>"  # no solutions to limit


def test_only_the_top_level_limit_counts():
    inner = "SELECT * WHERE { { SELECT ?s WHERE { ?s ?p ?o } LIMIT 5 } }"
    text = checked(inner)[0]
    assert top_limit(text) == 50 and "LIMIT 5" in text  # the subquery's LIMIT is no limit on the answer
    text = checked("SELECT * WHERE { { SELECT ?s WHERE { ?s ?p ?o } LIMIT 500 } } OFFSET 3")[0]
    root = algebra.translateQuery(parseQuery(text)).algebra.p
    assert root.length == 50 and root.start == 3 and "LIMIT 500" in text
    text = checked("SELECT ?s WHERE { ?s ?p ?o } OFFSET 3")[0]  # OFFSET without a LIMIT
    assert top_limit(text) == 50 and algebra.translateQuery(parseQuery(text)).algebra.p.start == 3
    text = checked("SELECT ?s WHERE { ?s ?p ?o } VALUES ?s { <http://x/a> }")[0]  # a trailing VALUES clause
    assert top_limit(text) == 50 and text.rstrip().endswith("}")


def test_sparql_on_graphdb_clamps_the_limit(graphdb_stand_in):
    store, sent = graphdb_stand_in

    result = tools_call(store, "sparql", {"query": "SELECT ?s WHERE { ?s a <urn:x:Thing> } LIMIT 10000000"})

    assert not result.is_error and result.structured_content["values"]["store"] == "graphdb"
    (query,) = sent
    assert "10000000" not in query and top_limit(query) == 50


def test_sparql_on_graphdb_stops_at_the_deadline(monkeypatch):
    monkeypatch.setattr(guards, "TIMEOUT", 0.3)
    release = threading.Event()

    def slow(query, timeout=10):  # a reader that keeps sending (each read within its socket timeout)
        release.wait(5)
        return {"rows": []}

    monkeypatch.setattr(graphdb_module, "select_as_reader", slow)
    began = time.monotonic()
    try:
        result = tools_call(GraphDBRules("b"), "sparql", {"query": "SELECT ?s WHERE { ?s a <urn:x:Thing> }"})
        elapsed = time.monotonic() - began
    finally:
        release.set()

    assert result.is_error and "longer than" in text_of(result) and elapsed < 3


def test_sparql_on_graphdb_keeps_the_answer_key_out(graphdb_stand_in):
    store, sent = graphdb_stand_in
    flag = f"<{KG}phmsaSignificantFlag>"
    refused = (f"{PREFIX}SELECT ?i ?v WHERE {{ ?i kg:phmsaSignificantFlag ?v }}",
               f"SELECT ?i WHERE {{ ?i {flag} true }}",
               f"ASK {{ ?i {flag} true }}",
               f"PREFIX x: <{KG}phmsaSignif>\nSELECT ?i ?v WHERE {{ ?i x:icantFlag ?v }}",  # whole only after expansion
               f"SELECT ?i WHERE {{ ?i <{KG}phmsa\\u0053ignificantFlag> ?v }}",  # an escaped letter
               f"{PREFIX}SELECT ?i WHERE {{ ?i kg:PHMSASIGNIFICANTFLAG ?v }}",
               'SELECT ?i WHERE { ?i a ?t FILTER(CONTAINS("phmsasignificantflag", STR(?t))) }',
               f"{PREFIX}CONSTRUCT {{ ?i kg:x ?v }} WHERE {{ ?i kg:phmsaSignificantFlag ?v }}")
    for query in refused:
        result = tools_call(store, "sparql", {"query": query})
        assert result.is_error, query
        assert "answer key" in text_of(result), query
    assert sent == []  # none of them reached GraphDB
    assert not tools_call(store, "sparql", {"query": f"{PREFIX}SELECT ?s WHERE {{ ?s a kg:Section }}"}).is_error
    assert len(sent) == 1 and top_limit(sent[0]) == 50
    # the flag is in the `answer-key` graph, which GraphDB never receives, so these are no longer refused
    for query in (f"DESCRIBE <{incident_iri('hl', '20100181')}>",
                  f"{PREFIX}DESCRIBE ?i WHERE {{ ?i a kg:Incident }} LIMIT 1",
                  'SELECT ?i ?v WHERE { ?i ?p ?v FILTER(STRENDS(STR(?p), "Flag")) }',
                  f"{PREFIX}SELECT ?i WHERE {{ ?i a kg:Incident FILTER EXISTS {{ ?i ?p true }} }}",
                  "CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }"):
        assert checked(query, graphdb=True)[0], query
    assert not tools_call(store, "sparql", {"query": "SELECT ?s ?p WHERE { ?s ?p true }"}).is_error  # the tool path
    # on rdflib the flag isn't loaded at all: the rules store reads no incident graph
    assert "phmsa-incidents" not in rules.RULES_GRAPHS and "derived" not in rules.RULES_GRAPHS


class Counting:
    """A rules store that counts the selects it is asked, and moves a clock on by `tick` seconds for each."""

    def __init__(self, inner, clock=None, tick=0.0):
        self.inner, self.store, self.build_id = inner, inner.store, inner.build_id
        self.calls: list = []
        self.clock, self.tick = clock, tick

    def select(self, query, bindings=None):
        self.calls.append(bindings)
        if self.clock is not None:
            self.clock[0] += self.tick
        return self.inner.select(query, bindings)

    def run(self, query):
        return self.inner.run(query)


def test_follow_references_asks_once_per_level(tiny_rules):
    store = Counting(tiny_rules)

    chain = tools_call(store, "follow_references", {"section": "195.452", "depth": 2}).structured_content["values"]

    assert len(store.calls) <= 2  # one select per level, not one per section
    assert [(e["from"], e["to"], e["depth"]) for e in chain["references"]] == [
        ("195.452", "195.402", 1), ("195.452", "195.450", 1), ("195.402", "195.450", 2)]
    assert chain["truncated"] is False
    assert len(store.calls[1]) == 2  # the second level's frontier went in one VALUES list


def test_follow_references_caps_the_edges(tiny_rules):
    targets = tuple(f"195.{n}" for n in range(300, 360))
    section(tiny_rules.graph, "195.200", "A hub.", refers=targets)
    for number in targets:
        section(tiny_rules.graph, number, f"Target {number}.")

    hub = tools_call(tiny_rules, "follow_references", {"section": "195.200", "depth": 2}).structured_content["values"]

    assert len(hub["references"]) == guards.MAX_ROWS and hub["truncated"] is True


def test_follow_references_stops_at_the_deadline(tiny_rules, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(rules_tools, "monotonic", lambda: clock[0])
    store = Counting(tiny_rules, clock, tick=guards.TIMEOUT + 1)

    chain = tools_call(store, "follow_references", {"section": "195.452", "depth": 3}).structured_content["values"]

    assert len(store.calls) == 1 and chain["truncated"] is True and "time limit" in chain["reason"]
    assert [e["depth"] for e in chain["references"]] == [1, 1]


def test_section_text_keeps_the_newest_versions():
    g = Graph()
    section(g, "195.452", "Pipeline integrity management.")
    starts = [date(2016, 12, 19) + timedelta(days=30 * n) for n in range(60)]
    for start, until in zip(starts, [*starts[1:], None]):
        wording(g, "195.452", start, until, f"Made-up wording from {start}.")

    values = tools_call(RdflibRules(graph=g, build_id="b"), "section_text",
                        {"section": "195.452", "on": "2026-01-01"}).structured_content["values"]

    froms = [v["from"] for v in values["versions"]]
    assert len(froms) == 50 and froms == sorted(froms) and froms[-1] == starts[-1].isoformat()
    assert values["wording"] == f"Made-up wording from {starts[-1]}."


def test_section_text_reads_the_amendment_record_the_build_writes():
    baseline = date(2016, 12, 19)
    sections = [Section(iri=section_iri("195.402"), number="195.402", part=195, title="Procedural manual.",
                        amended=[date(2001, 5, 1)]),
                Section(iri=section_iri("195.100"), number="195.100", part=195, title="Scope.",
                        amendments_complete=False),
                Section(iri=section_iri("190.203"), number="190.203", part=190, title="Inspections.", stub=True)]
    versions = [SectionVersion(iri=version_iri(n, baseline), section_number=n, in_force_from=baseline,
                               substantive=True, removed=False, text=f"The made-up wording of {n}.")
                for n in ("195.402", "195.100")]
    graph = to_graph(FactSet(sections=sections, versions=versions))
    complete = kg("amendmentsComplete")
    assert graph.value(URIRef(section_iri("195.402")), complete) == Literal(True)
    assert graph.value(URIRef(section_iri("195.100")), complete) == Literal(False)
    assert graph.value(URIRef(section_iri("190.203")), complete) is None  # a stub's record is unknown
    assert graph_name(section_iri("195.402"), str(complete)) == "ecfr"
    store = RdflibRules(graph=graph, build_id="b")

    whole = tools_call(store, "section_text", {"section": "195.402", "on": "2015-01-01"}).structured_content["values"]
    partial = tools_call(store, "section_text", {"section": "195.100", "on": "2015-01-01"}).structured_content["values"]

    assert whole["wording_may_differ"] is False and whole["version_from"] == baseline.isoformat()
    assert whole["wording"] == "The made-up wording of 195.402."
    assert partial["wording_may_differ"] is True and "wording" not in partial


def test_incident_ids_need_a_system_and_a_report_number():
    for tool in ("check_significance", "narrative_evidence"):
        result = call(build_server(ReadDriver()), tool, {"incident": "20100181"})
        assert result.is_error and "ValueError" in text_of(result) and "hl/20100181" in text_of(result), tool


def test_the_topic_search_embeds_before_its_transaction(tiny_rules):
    driver = ReadDriver({rules_tools.RULE_INDEX: [{"name": "rule_chunks"}]})
    embedder = Watching(driver)

    result = call(build_server(driver, rules=tiny_rules, embedder=embedder), "sections_for_topic", {"topic": "scope"})

    assert not result.is_error and embedder.inside == [False]


class Watching(StubEmbedder):
    """A stub embedder that notes whether the driver was inside a read transaction when it was asked."""

    def __init__(self, driver):
        super().__init__(dim=8)
        self.driver, self.inside = driver, []

    def embed(self, texts):
        self.inside.append(self.driver._reading)
        return super().embed(texts)


def test_bound_adds_only_the_prefixes_a_query_does_not_declare():
    # GraphDB refuses a prefix declared twice ("Multiple prefix declarations for prefix 'kg'"); rdflib doesn't mind
    from phmsa_kg.mcp_server.rules import PREFIXES

    query = (config.QUERIES_DIR / "cq1.sparql").read_text()  # declares kg, rdfs and xsd itself
    text = bound(query, None)
    for prefix in ("kg", "rdfs", "xsd"):
        assert len(re.findall(rf"(?im)^\s*PREFIX\s+{prefix}:", text)) == 1, prefix
    assert bound("SELECT ?s WHERE { ?s ?p ?o }", None).startswith(PREFIXES)  # a bare query gets them all
