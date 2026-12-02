"""The extraction layer for final orders: quotes located in code, request rules, a stand-in batch end to end, and the
outcomes that reach the graph (from the maintainer's hand labels only, Decision 4). Every text here is invented, and
nothing calls the network."""

import json
import re
from datetime import date
from types import SimpleNamespace

import pytest
from test_llm import FakeBatches, message
from test_mcp_server import ReadDriver

from phmsa_kg import config
from phmsa_kg.extract import orders, quotes, schemas
from phmsa_kg.extract.quotes import locate
from phmsa_kg.facts.models import AllegedViolation, FinalOrder, OrderOutcome
from phmsa_kg.facts.rdf import KG, graph_name, to_graph, write_graphs
from phmsa_kg.ids import case_iri, final_order_iri, violation_iri
from phmsa_kg.llm import batches, calls, spend
from phmsa_kg.snapshot.verify import load_snapshot, source_of
from phmsa_kg.validate.gate import run_gate

SENTINEL = "SENTINEL-QUOTE-4417"
CPF = "3-2020-5001"


# --- quotes ---

def test_locate_ignores_case_and_whitespace():
    text = "The  operator\nfailed to  inspect the line. Done."
    found = locate("THE OPERATOR failed   to inspect", text)
    assert found is not None and found.count == 1
    assert text[found.start:found.end] == "The  operator\nfailed to  inspect"
    assert locate("   ", text) is None and locate("the operator inspected", text) is None


def test_locate_counts_repeats():
    found = locate("A LEAK", "a leak. Then a leak. And a Leak.")
    assert (found.start, found.count) == (0, 3)
    assert locate("aa", "aaa").count == 2  # occurrences may overlap


def test_a_quote_across_a_name_token_is_refused():
    text = "Mr. [NAME] told the operator to stop. Later the operator stopped."
    assert locate("Mr. [NAME] told", text) is None  # runs across the token
    assert locate("[NAME] told the operator", text) is None  # starts on it
    assert locate("the operator to stop. Later the Mr. [NAM", text) is None
    assert locate("told the operator", text) is not None  # next to the token, not across it
    assert locate("Mr.", text) is not None
    twice = "told the operator [NAME] told the operator"
    assert locate("operator [NAME] told", twice) is None
    assert locate("told the operator", twice).count == 2


def test_a_repeat_that_crosses_a_name_is_not_counted():
    found = locate("the operator", "the operator [NAME] the operator")
    assert found.count == 2  # neither crosses the token
    found = locate("operator [NAME]", "the operator [NAME] the operator")
    assert found is None
    assert quotes.MARKERS  # the name token, and the e-mail and phone markers the scrub leaves


# --- checking what the model returned ---

def violations():
    return [AllegedViolation(iri=violation_iri(CPF, citation), case_iri=case_iri(CPF), citation=citation,
                             section_number=number, paragraph=None, category_iri=None)
            for citation, number in (("195.452(h)", "195.452"), ("195.402(a)", "195.402"),
                                     ("195.54(b)", "195.54"))]


def outcome(index, kind="upheld", quote="the operator failed to inspect", iri=None):
    return schemas.Outcome(alleged_violation=iri or violations()[index].iri, outcome=kind, quote=quote)


TEXT = "In this order the operator failed to inspect the line. The item on records was withdrawn by staff."


def test_check_outcomes_drops_unknown_violations_and_missing_quotes():
    result = schemas.OrderOutcomes(case=case_iri(CPF), document="final order", outcomes=[
        outcome(0),
        outcome(0, quote="the operator failed to inspect"),  # a second outcome for the same violation
        outcome(1, "withdrawn", f"{SENTINEL} is not in the text"),
        outcome(None, iri="id/case/other/violation/195.1-a"),
        outcome(2, "withdrawn", "THE ITEM ON RECORDS was   withdrawn")])
    kept, dropped = orders.check_outcomes(result, TEXT, violations())
    assert [(o.alleged_violation, o.outcome) for o in kept] == [(violations()[0].iri, "upheld"),
                                                                (violations()[2].iri, "withdrawn")]
    assert sorted(d.reason for d in dropped) == [orders.NOT_IN_TEXT, orders.UNKNOWN_VIOLATION, orders.REPEATED]
    logged = (config.cache_dir() / "review" / "order-outcome-drops.jsonl").read_text()
    assert SENTINEL not in logged and len(logged.splitlines()) == 3  # counts and IRIs, never the quote


def test_check_outcomes_reads_a_batch_reply_and_counts_name_candidates():
    text = "Mr. Zzyzx Quibble agreed that the operator failed to inspect the line."
    reply = schemas.OrderOutcomes(case=case_iri(CPF), document="final order", outcomes=[
        outcome(0, quote="Mr. Zzyzx Quibble agreed that the operator failed")]).model_dump_json()
    plain = {"content": [{"type": "text", "text": reply}], "stop_reason": "end_turn"}
    kept, dropped = orders.check_outcomes(plain, text, violations())
    assert len(kept) == 1 and dropped == []
    assert orders.name_candidates(kept) == 1  # counted for the privacy pass; the name itself is never returned
    entry = json.loads((config.cache_dir() / "review" / "order-outcome-checks.jsonl").read_text())
    assert entry["name_candidates"] == 1 and "Zzyzx" not in json.dumps(entry)
    assert orders.check_outcomes({"content": [{"type": "text", "text": "not json"}]}, TEXT, violations()) == ([], [])


# --- the request ---

def test_order_requests_follow_the_request_rules():
    prompt = orders.load_prompt()
    request = orders.order_request(case_iri(CPF), TEXT, violations(), prompt)
    params = request["params"]
    assert request["custom_id"] == case_iri(CPF)
    assert not {"temperature", "top_p", "top_k"} & set(params) and params["messages"][-1]["role"] == "user"
    calls.refuse_forbidden(params)
    assert params["model"] == "claude-haiku-5-5" and params["thinking"] == {"type": "disabled"}
    assert params["output_config"]["effort"] == "low"
    assert params["output_config"]["format"] == {"type": "json_schema", "schema": schemas.output_schema()}
    (system,) = params["system"]
    assert system["text"] == prompt and system["cache_control"] == {"type": "ephemeral"}
    assert len(prompt) > 2000  # Haiku 5.5 ignores a cached prefix under 512 tokens
    content = params["messages"][-1]["content"]
    assert all(v.iri in content and v.citation in content for v in violations())
    assert content.index(violations()[-1].iri) < content.index(TEXT)  # the violations, then the text
    assert orders.VERSION == "order-outcomes-v1" and orders.PURPOSE == "order-outcomes"
    assert orders.TRIED_VERSIONS == ("order-outcomes-v2", "order-outcomes-v3")
    assert all(len(orders.load_prompt(version)) > 2000 for version in orders.TRIED_VERSIONS)


def test_the_schema_is_a_closed_object_with_the_three_outcomes():
    schema = schemas.output_schema()
    assert schema["additionalProperties"] is False and "title" not in schema
    text = json.dumps(schema)
    assert all(word in text for word in ('"upheld"', '"withdrawn"', '"not decided"'))
    assert text.count('"additionalProperties": false') >= 2


# --- a stand-in batch, end to end ---

class OrderBatches(FakeBatches):
    """Answers each request with the outcomes scripted for its custom ID, as a batch result's JSON text."""

    def __init__(self, replies):
        super().__init__({batches.wire_id(case): ["ok"] for case in replies})
        self.replies = replies
        self.case_of = {batches.wire_id(case): case for case in replies}  # the API gets IDs it takes, not the IRIs

    def results(self, batch_id):
        for custom_id in reversed(self.current):
            case = self.case_of[custom_id]
            text = schemas.OrderOutcomes(case=case, document="final order",
                                         outcomes=self.replies[case]).model_dump_json()
            yield SimpleNamespace(custom_id=custom_id, result=SimpleNamespace(
                type="succeeded", message=message(text=text, u=SimpleNamespace(
                    input_tokens=5000, output_tokens=300, cache_creation_input_tokens=0,
                    cache_read_input_tokens=0))))


def two_cases():
    other = "3-2021-5002"
    first = SimpleNamespace(iri=case_iri(CPF), cpf=CPF, violations=violations())
    second_violation = AllegedViolation(iri=violation_iri(other, "195.402(c)"), case_iri=case_iri(other),
                                        citation="195.402(c)", section_number="195.402", paragraph=None,
                                        category_iri=None)
    return [first, SimpleNamespace(iri=case_iri(other), cpf=other, violations=[second_violation])], second_violation


def test_a_stand_in_batch_runs_end_to_end():
    cases, second = two_cases()
    texts = {CPF: TEXT, cases[1].cpf: "The operator corrected the item. The order finds a violation."}
    batch = OrderBatches({cases[0].iri: [outcome(0), outcome(2, "withdrawn", "the item on records was withdrawn")],
                          cases[1].iri: [outcome(None, "upheld", "The order finds a violation", second.iri)]})
    client = SimpleNamespace(messages=SimpleNamespace(batches=batch))
    run = orders.extract(client, cases, texts, poll_seconds=0)
    assert batch.created == 1 and sorted(batch.submitted[0]) == sorted(batches.wire_id(c.iri) for c in cases)
    assert {iri: [(o.alleged_violation, o.outcome) for o in kept] for iri, kept in run.kept.items()} == {
        cases[0].iri: [(violations()[0].iri, "upheld"), (violations()[2].iri, "withdrawn")],
        cases[1].iri: [(second.iri, "upheld")]}
    assert run.dropped == {} and run.missing == []
    cost = [json.loads(line) for line in spend.USAGE_LOG.read_text().splitlines() if '"kind"' not in line]
    assert len(cost) == 2 and all(line["batch"] and line["purpose"] == "order-outcomes" for line in cost)
    again = orders.extract(client, cases, texts, poll_seconds=0)  # from the result cache: no second batch
    assert batch.created == 1 and again.kept == run.kept
    cached = orders.cached_readings(cases, texts)  # and test 5 reads them without any client
    assert cached.kept == run.kept
    assert orders.cached_readings(cases, texts, "order-outcomes-v2").kept == {}  # another prompt's readings are apart


def test_a_case_with_no_reply_is_listed_as_missing():
    cases, _ = two_cases()
    batch = FakeBatches({batches.wire_id(cases[0].iri): ["refusal"], batches.wire_id(cases[1].iri): ["ok"]})
    client = SimpleNamespace(messages=SimpleNamespace(batches=batch))
    run = orders.extract(client, cases, {CPF: TEXT, cases[1].cpf: "text"}, poll_seconds=0)
    assert run.missing == [c.iri for c in cases]  # a refused reply, and one that doesn't fit the schema


def test_a_case_without_a_text_is_never_sent():
    cases, _ = two_cases()
    batch = OrderBatches({cases[0].iri: []})
    client = SimpleNamespace(messages=SimpleNamespace(batches=batch))
    run = orders.extract(client, cases, {CPF: TEXT}, poll_seconds=0)
    assert batch.submitted == [[batches.wire_id(cases[0].iri)]] and run.missing == [cases[1].iri]


# --- the order texts are verified (Task 2's F17) ---

def test_the_order_texts_are_verified():
    assert "final-orders-sample" in config.BUILD_SOURCES
    snapshot = load_snapshot()
    assert source_of(config.FINAL_ORDERS_DIR, snapshot) == "final-orders-sample"
    assert source_of(config.FINAL_ORDERS_DIR / "manifest.csv", snapshot) == "final-orders-sample"
    assert config.FINAL_ORDERS_DIR == config.RAW_DIR / "final_orders_sample"


# --- hand labels into outcomes ---

def sheet(tmp_path, rows):
    from phmsa_kg.extract import labels

    path = tmp_path / "labels.csv"
    path.write_text(",".join(labels.LABEL_COLUMNS) + "\n" + "".join(",".join(row) + "\n" for row in rows))
    return path


def final_order():
    return FinalOrder(iri=final_order_iri(CPF), case_iri=case_iri(CPF), cpf=CPF, doc_type="Final Order",
                      date=date(2021, 1, 2), url="https://example.org/order.pdf", words=100)


def test_labels_become_outcomes_only_when_decided(tmp_path):
    from phmsa_kg.extract import labels

    v = violations()
    path = sheet(tmp_path, [[case_iri(CPF), v[0].iri, "195.452(h)", "Upheld", "p. 3"],
                            [case_iri(CPF), v[1].iri, "195.402(a)", "withdrawn", ""],
                            [case_iri(CPF), v[2].iri, "195.54(b)", "not decided", ""],
                            [case_iri(CPF), "id/case/x/violation/y", "195.1", "upheld", ""],  # not a violation here
                            ["id/case/none", "id/case/none/violation/y", "195.1", "upheld", ""]])  # no order here
    problems: list[str] = []
    cases = [SimpleNamespace(iri=case_iri(CPF), violations=v)]
    found = labels.outcomes_from_labels(path, cases, [final_order()], problems)
    assert [(o.violation_iri, o.outcome, o.where, o.order_iri, o.decided_by) for o in found] == [
        (v[0].iri, "upheld", "p. 3", final_order_iri(CPF), "maintainer's hand label"),
        (v[1].iri, "withdrawn", None, final_order_iri(CPF), "maintainer's hand label")]
    assert len(problems) == 2 and all("label" in p for p in problems)


def test_a_label_for_a_case_outside_the_slice_is_counted_not_quarantined(tmp_path):
    from phmsa_kg.extract import labels

    v = violations()
    other = "id/case/other/violation/195.1"
    path = sheet(tmp_path, [[case_iri(CPF), v[0].iri, "195.452(h)", "upheld", ""],
                            [case_iri("other"), other, "195.1", "upheld", ""],
                            ["id/case/none", "id/case/none/violation/y", "195.1", "upheld", ""]])
    cases = [SimpleNamespace(iri=case_iri(CPF), violations=v)]
    problems: list[str] = []
    counts: dict[str, int] = {}
    found = labels.outcomes_from_labels(path, cases, [final_order()], problems, sample=[CPF, "other"], counts=counts)
    assert [o.violation_iri for o in found] == [v[0].iri]
    assert counts == {"out_of_slice": 1}
    assert len(problems) == 1 and "id/case/none/violation/y" in problems[0]


def test_no_labels_means_no_outcomes_and_a_missing_sheet_is_fine(tmp_path):
    from phmsa_kg.extract import labels

    v = violations()
    blank = sheet(tmp_path, [[case_iri(CPF), v[0].iri, "195.452(h)", "", ""]])
    cases = [SimpleNamespace(iri=case_iri(CPF), violations=v)]
    problems: list[str] = []
    assert labels.outcomes_from_labels(blank, cases, [final_order()], problems) == []
    assert labels.outcomes_from_labels(tmp_path / "absent.csv", cases, [final_order()], problems) == []
    assert problems == []


def test_an_unknown_label_is_refused(tmp_path):
    from phmsa_kg.extract import labels

    path = sheet(tmp_path, [[case_iri(CPF), violations()[0].iri, "195.452(h)", "sustained", ""]])
    with pytest.raises(labels.BadLabel, match="sustained"):
        labels.read_labels(path)


def test_the_manifest_gives_final_orders_for_known_cases(tmp_path):
    from phmsa_kg.extract import labels

    manifest = tmp_path / "manifest.csv"
    manifest.write_text("cpf,doc_type,date,url,sha256_pdf,words\n"
                        f"{CPF},Final Order,2021-01-02,https://example.org/a.pdf,abc,100\n"
                        "9-9999-1,Consent Order,2021-01-03,https://example.org/b.pdf,abc,50\n")
    cases = [SimpleNamespace(iri=case_iri(CPF), cpf=CPF)]
    (found,) = labels.final_orders_for(manifest, cases)
    assert (found.iri, found.case_iri, found.date, found.words) == (final_order_iri(CPF), case_iri(CPF),
                                                                     date(2021, 1, 2), 100)
    assert labels.final_orders_for(tmp_path / "absent.csv", cases) == []


# --- the graph ---

def facts_with_outcomes(facts):
    v = facts.cases[0].violations
    facts.final_orders = [final_order()]
    facts.order_outcomes = [
        OrderOutcome(violation_iri=v[0].iri, order_iri=final_order_iri(CPF), outcome="upheld", where="p. 3"),
        OrderOutcome(violation_iri=v[1].iri, order_iri=final_order_iri(CPF), outcome="withdrawn")]
    return facts


def test_outcomes_reach_the_graph_beside_the_allegation(tiny_facts_with_cases, tmp_path):
    from rdflib import RDF, URIRef

    facts = facts_with_outcomes(tiny_facts_with_cases)
    graph = to_graph(facts)
    v = facts.cases[0].violations
    first, second, third = (URIRef(item.iri) for item in v)
    order = URIRef(final_order_iri(CPF))
    for violation in (first, second, third):  # still an alleged violation, cited and listed by its case
        assert (violation, RDF.type, KG.AllegedViolation) in graph
        assert (URIRef(case_iri(CPF)), KG.alleges, violation) in graph
    assert graph.value(first, KG.orderOutcome).toPython() == "upheld"
    assert graph.value(second, KG.orderOutcome).toPython() == "withdrawn"
    assert graph.value(first, KG.outcomeSource) == order and graph.value(first, KG.outcomeWhere).toPython() == "p. 3"
    assert graph.value(third, KG.orderOutcome) is None and graph.value(third, KG.outcomeSource) is None
    assert (order, RDF.type, KG.FinalOrder) in graph and (order, KG.finalOrderOf, URIRef(case_iri(CPF))) in graph
    assert graph.value(first, KG.citationAsWritten) is not None  # the allegation as written stays
    run_gate(graph, config.SHAPES_FILE)  # and the shapes hold
    named = {graph_name(str(s), str(p)) for s, p, o in graph if str(p) in {str(KG.orderOutcome), str(KG.outcomeSource),
                                                                          str(KG.outcomeWhere)}}
    assert named == {"order-outcomes"} and graph_name(str(order), str(RDF.type)) == "order-outcomes"
    files = write_graphs(graph, load_snapshot(), "b1", tmp_path)
    assert files["order-outcomes"]["iri"].startswith(config.GRAPH + "order-outcomes/") and files["order-outcomes"][
        "graphdb"]
    from rdflib import Graph
    from rdflib.namespace import PROV

    provenance = Graph().parse(tmp_path / files["provenance"]["file"])
    agents = list(provenance.objects(URIRef(files["order-outcomes"]["iri"]), PROV.wasAttributedTo))
    assert len(agents) == 1 and "hand-label" in str(agents[0])  # who decided: the maintainer's labels
    outcomes_graph = Graph().parse(tmp_path / files["order-outcomes"]["file"])
    assert (first, KG.orderOutcome, None) in outcomes_graph and (third, KG.orderOutcome, None) not in outcomes_graph
    enforcement = Graph().parse(tmp_path / files["phmsa-enforcement"]["file"])
    assert (first, KG.citationAsWritten, None) in enforcement and (first, KG.orderOutcome, None) not in enforcement


def test_an_outcome_without_its_source_fails_the_shapes(tiny_facts_with_cases):
    from rdflib import Literal, URIRef

    from phmsa_kg.validate.gate import GateFailed

    facts = tiny_facts_with_cases
    graph = to_graph(facts)
    graph.add((URIRef(facts.cases[0].violations[0].iri), KG.orderOutcome, Literal("upheld")))
    with pytest.raises(GateFailed):
        run_gate(graph, config.SHAPES_FILE)
    graph.remove((None, KG.orderOutcome, None))
    graph.add((URIRef(facts.cases[0].violations[0].iri), KG.orderOutcome, Literal("not decided")))
    with pytest.raises(GateFailed):  # only a decided outcome is recorded
        run_gate(graph, config.SHAPES_FILE)


def test_outcomes_reach_neo4j_rows_beside_the_allegation(tiny_facts_with_cases):
    import yaml

    from phmsa_kg.load.neo4j_loader import to_rows

    facts = facts_with_outcomes(tiny_facts_with_cases)
    mapping = yaml.safe_load(config.MAPPING_FILE.read_text())
    nodes, rels = to_rows(facts, {}, mapping)
    rows = {row["iri"]: row for row in nodes["AllegedViolation"]}
    v = facts.cases[0].violations
    assert rows[v[0].iri]["order_outcome"] == "upheld" and rows[v[0].iri]["outcome_source"] == final_order_iri(CPF)
    assert rows[v[2].iri]["order_outcome"] is None and rows[v[2].iri]["outcome_source"] is None
    assert [row["iri"] for row in nodes["FinalOrder"]] == [final_order_iri(CPF)]
    assert rels["FINAL_ORDER_OF"] == [{"from": final_order_iri(CPF), "to": case_iri(CPF)}]
    assert mapping["sources"]["FinalOrder"] == "order-outcomes"


def test_cited_sections_counts_outcomes_with_their_sources():
    from phmsa_kg.mcp_server.graph_tools import CAUSES, CITED, GraphTools

    order = final_order_iri(CPF)
    rows = [{"iri": "id/cfr/49/195.452", "number": "195.452", "title": "Integrity", "citations": 3,
             "decided": [{"outcome": "upheld", "source": order, "violation": "v1"},
                         {"outcome": "upheld", "source": order, "violation": "v2"},
                         {"outcome": "withdrawn", "source": final_order_iri("3-2021-5002"), "violation": "v3"}]},
            {"iri": "id/cfr/49/195.402", "number": "195.402", "title": "Manual", "citations": 1, "decided": []}]
    cause = [{"iri": "id/cause/corrosion-failure", "label": "CORROSION FAILURE", "parent": None}]
    item = GraphTools(ReadDriver({CAUSES: cause, CITED: rows})).cited_sections("CORROSION FAILURE", "hl")
    first, second = item.values["sections"]
    assert first["status"] == "alleged" and first["citations"] == 3
    assert first["order_outcomes"] == [{"outcome": "upheld", "violations": 2, "sources": [order]},
                                       {"outcome": "withdrawn", "violations": 1,
                                        "sources": [final_order_iri("3-2021-5002")]}]
    assert second["order_outcomes"] == []
    assert order in item.sources and final_order_iri("3-2021-5002") in item.sources  # shown with its source


@pytest.mark.llm
def test_one_order_live(monkeypatch):
    """One tiny invented order through the live Haiku 5.5, unbatched: the reply fits the schema and its quote is in
    the text. Under $0.01. Skipped without credentials."""
    client = calls.make_client()
    if not client.auth_headers:
        pytest.skip("no Anthropic credentials (set ANTHROPIC_API_KEY in the environment or .env)")
    from phmsa_kg.llm.trace import Trace, new_run_id

    monkeypatch.delenv("PHMSA_KG_CACHE_DIR")  # the live test spends from the real, shared log
    monkeypatch.setattr(spend, "USAGE_LOG", config.cache_dir() / "llm-usage.jsonl")
    text = ("FINAL ORDER. The Notice alleged two items. Respondent violated item 1, 195.402(a), by failing to keep "
            "its procedures current; this item is found. Item 2, 195.452(h), is withdrawn.")
    mine = violations()[:2]
    request = orders.order_request(case_iri(CPF), text, mine, orders.load_prompt())
    reply = calls.create_validated(client, schemas.OrderOutcomes, purpose="smoke", role="extract",
                                   trace=Trace(new_run_id(), "smoke", build_id="live"),
                                   prompt_version=orders.VERSION, **request["params"])
    kept, _ = orders.check_outcomes(reply, text, mine)
    assert kept and all(locate(o.quote, text) for o in kept)


# --- the commands ---

def test_extract_orders_without_credentials_sends_nothing(monkeypatch, capsys):
    from phmsa_kg import cli
    from phmsa_kg.extract import labels

    cases, _ = two_cases()
    monkeypatch.setattr(labels, "sample_cases", lambda: cases)
    monkeypatch.setattr(labels, "read_texts", lambda: {CPF: TEXT})
    monkeypatch.setattr(calls, "make_client", lambda: SimpleNamespace(auth_headers={}, messages=None))
    assert cli.main(["extract", "orders"]) == 1
    assert "credentials" in capsys.readouterr().err


def test_extract_orders_prints_counts_only(monkeypatch, capsys):
    from phmsa_kg import cli
    from phmsa_kg.extract import labels

    cases, second = two_cases()
    texts = {CPF: TEXT, cases[1].cpf: f"{SENTINEL} order text"}
    batch = OrderBatches({cases[0].iri: [outcome(0)], cases[1].iri: [outcome(None, "upheld", SENTINEL, second.iri)]})
    monkeypatch.setattr(labels, "sample_cases", lambda: cases)
    monkeypatch.setattr(labels, "read_texts", lambda: texts)
    monkeypatch.setattr(calls, "make_client",
                        lambda: SimpleNamespace(auth_headers={"x": "y"}, messages=SimpleNamespace(batches=batch)))
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    assert cli.main(["extract", "orders"]) == 0
    printed = capsys.readouterr()
    assert "2 orders: 2 outcomes kept, 0 dropped" in printed.out and SENTINEL not in printed.out + printed.err


def test_extract_orders_never_sends_a_text_with_an_unreviewed_name(monkeypatch, capsys):
    from phmsa_kg import cli
    from phmsa_kg.extract import labels

    cases, _ = two_cases()
    monkeypatch.setattr(labels, "sample_cases", lambda: cases)
    monkeypatch.setattr(labels, "read_texts", lambda: {CPF: "Mr. Zzyzx Quibble signed it."})
    monkeypatch.setattr(calls, "make_client", lambda: pytest.fail("a client was made"))
    assert cli.main(["extract", "orders"]) == 1
    err = capsys.readouterr().err
    assert "1 name candidates not reviewed" in err and "Zzyzx" not in err


def test_eval_test5_writes_a_sheet_and_a_report_without_text(tmp_path, monkeypatch, capsys):
    from phmsa_kg import cli
    from phmsa_kg.evaluation import test5
    from phmsa_kg.extract import labels

    cases, _ = two_cases()
    monkeypatch.setattr(labels, "sample_cases", lambda: cases)
    monkeypatch.setattr(labels, "read_texts", dict)
    monkeypatch.setattr(config, "ORDER_LABELS_FILE", tmp_path / "labels.csv")
    monkeypatch.setattr(labels, "read_labels", lambda path=tmp_path / "labels.csv": {})
    monkeypatch.setattr(test5, "REPORT_FILE", tmp_path / "report.md")
    assert cli.main(["eval", "test5", "--sheet"]) == 0 and "Wrote 4 rows" in capsys.readouterr().out
    assert cli.main(["eval", "test5"]) == 0
    assert "No labels yet" in (tmp_path / "report.md").read_text()


def test_extract_orders_honours_a_keep_as_the_scrub_review_lists_it(monkeypatch, capsys):
    # the review lists an order's candidate under its file, raw/final_orders_sample/<case>.txt, keyed by the case
    from phmsa_kg import cli
    from phmsa_kg.extract import labels
    from phmsa_kg.snapshot.scrub import ORDERS, find_names, write_review
    from phmsa_kg.snapshot.verify import load_snapshot

    cases, _ = two_cases()
    text = "Mr. Zzyzx Quibble signed it."
    monkeypatch.setattr(labels, "sample_cases", lambda: cases)
    monkeypatch.setattr(labels, "read_texts", lambda: {CPF: text})
    review = config.PRIVATE_DIR / f"name-review-{load_snapshot(config.DATA_DIR).tag}.csv"
    write_review(find_names([(f"{ORDERS}/{CPF}.txt", CPF, text)]), review)  # as `snapshot scrub --find` writes it
    review.write_bytes(re.sub(rb",(\r?\n)", rb",keep\1", review.read_bytes()))
    monkeypatch.setattr(calls, "make_client", lambda: SimpleNamespace(auth_headers={}))
    assert cli.main(["extract", "orders"]) == 1
    err = capsys.readouterr().err
    assert "name candidates" not in err and "No Anthropic credentials" in err  # past the privacy check
