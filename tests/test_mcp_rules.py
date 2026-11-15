"""The rules, significance, record and SPARQL tools of the domain server, over rdflib and a stand-in driver."""

import json
import threading
import time
from datetime import date

import pytest
from rdflib import XSD, Graph, Literal, URIRef
from rdflib.namespace import RDF, RDFS
from test_mcp_server import ReadDriver, call, list_tools, text_of

from phmsa_kg import config
from phmsa_kg.ids import incident_iri, operator_iri, section_iri, version_iri
from phmsa_kg.mcp_server import guards, record_tools, rules
from phmsa_kg.mcp_server.rules import RdflibRules, RulesError, bound, checked, values_clause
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
    while not tiny_rules._pending.done() and time.time() < deadline:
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
