"""Test 2 (the pilot's scores, the hand-check sheet and the read-all decision) and the findings in the graph, which reach
a build only when the decision says read all. Every text here is invented, and nothing calls the network."""

import csv
import json

import pytest
import yaml
from rdflib import RDF, Graph, URIRef
from rdflib.namespace import PROV
from test_extract_narratives import TEXT, NarrativeBatches, client_for, reading, three
from test_mcp_server import call

from phmsa_kg import config
from phmsa_kg.evaluation import test2
from phmsa_kg.extract import narratives
from phmsa_kg.facts import findings
from phmsa_kg.facts.rdf import KG, graph_name, to_graph, write_graphs
from phmsa_kg.ids import incident_iri, run_iri
from phmsa_kg.load.neo4j_loader import load, to_rows
from phmsa_kg.snapshot.verify import load_snapshot
from phmsa_kg.validate.gate import GateFailed, run_gate

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())
RUN = "20261120T140311Z-a1b2"
BATCH = "20261119T090000Z-c3d4"
SHA = "ab" * 32


# --- scoring ---

def test_macro_f1_on_a_toy_confusion_matrix():
    gold = {"a": "CORROSION FAILURE", "b": "CORROSION FAILURE", "c": "EXCAVATION DAMAGE", "d": "OTHER ACCIDENT CAUSE",
            "e": "EXCAVATION DAMAGE"}
    predicted = {"a": "CORROSION FAILURE", "b": "EXCAVATION DAMAGE", "c": "EXCAVATION DAMAGE",
                 "d": "OTHER INCIDENT CAUSE"}  # nothing for e; the other file's name for "other" is the same category
    scores = test2.f1_per_category(gold, predicted)
    corrosion, excavation, other = (scores[narratives.canonical_category(name)] for name in
                                    ("CORROSION FAILURE", "EXCAVATION DAMAGE", "OTHER ACCIDENT CAUSE"))
    assert (corrosion.precision, corrosion.recall, corrosion.support) == (1.0, 0.5, 2)
    assert corrosion.f1 == pytest.approx(2 / 3)
    assert (excavation.precision, excavation.recall, excavation.f1) == (0.5, 0.5, 0.5)
    assert (other.precision, other.recall, other.f1, other.support) == (1.0, 1.0, 1.0, 1)
    assert scores["macro"].f1 == pytest.approx((2 / 3 + 0.5 + 1) / 3)
    assert set(scores) == {"CORROSION FAILURE", "EXCAVATION DAMAGE", "OTHER CAUSE", "macro"}  # only classes with support


def test_stats_count_narratives_with_findings_and_with_a_planner_signal():
    def checked(*types):
        found = [narratives.Located(type=t, quote="q", start=0, end=1) for t in types]
        return narratives.CheckedReading("i", "CORROSION FAILURE", "EXTERNAL CORROSION", found)

    kept = {"1": checked("action_taken"), "2": checked("action_taken", "missed_by_inspection"), "3": checked(),
            "4": checked("cause_uncertain", "prior_failure_here"), "5": checked("contributing_condition")}
    stats = test2.finding_stats(kept)
    assert (stats.narratives, stats.with_findings, stats.with_signal) == (5, 4, 3)
    assert stats.by_type == {"action_taken": 2, "missed_by_inspection": 1, "cause_uncertain": 1,
                             "prior_failure_here": 1, "contributing_condition": 1}
    assert test2.finding_stats({}).narratives == 0  # nothing to divide


# --- the hand-check sheet and the decision ---

def made_up(per_type=30):
    """Made-up sentences, `per_type` findings of each of the five types, over made-up incidents."""
    kept = {}
    for kind in narratives.FINDING_TYPES:
        for n in range(per_type):
            iri = incident_iri("hl", f"{kind}-{n}")
            kept[iri] = narratives.CheckedReading(iri, None, None, [narratives.Located(
                type=kind, quote=f"A made-up {kind} sentence number {n}.", start=0, end=10)])
    return kept


def test_the_sheet_samples_24_per_type_in_hash_order(tmp_path):
    rows = test2.sheet_rows(made_up())
    assert len(rows) == 120 and {t: sum(r["type"] == t for r in rows) for t in narratives.FINDING_TYPES} == {
        t: 24 for t in narratives.FINDING_TYPES}
    assert test2.sheet_rows(made_up()) == rows and test2.sheet_rows(dict(reversed(list(made_up().items())))) == rows
    assert all(r["correct"] == "" and r["note"] == "" for r in rows)
    first = next(r for r in rows if r["type"] == "action_taken")
    assert first["finding"].startswith(first["incident"] + "/finding/narrative-v1/")  # the finding's IRI
    few = test2.sheet_rows(made_up(per_type=5))
    assert len(few) == 25  # up to 24 each: fewer when there are fewer
    path = tmp_path / "findings-check.csv"
    assert test2.write_sheet(path, rows) == 120
    written = list(csv.DictReader(path.open()))
    assert list(written[0]) == ["finding", "incident", "type", "quote", "correct", "note"] and len(written) == 120


def test_a_filled_sheet_is_never_overwritten(tmp_path):
    path = tmp_path / "findings-check.csv"
    rows = test2.sheet_rows(made_up())
    test2.write_sheet(path, rows)
    text = path.read_text().replace(",,\n", ",yes,\n", 1)
    path.write_text(text)
    with pytest.raises(test2.SheetHasChecks):
        test2.write_sheet(path, rows)
    assert path.read_text() == text
    path.write_text(text.replace(",yes,", ",,"))
    assert test2.write_sheet(path, rows) == 120  # a blank sheet may be written again


def fill(path, correct, total=100):
    rows = test2.sheet_rows(made_up(per_type=total // 5))[:total]
    for number, row in enumerate(rows):
        row["correct"] = "yes" if number < correct else "no"
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=test2.SHEET_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def test_the_read_all_decision_from_a_filled_sheet(tmp_path):
    path = tmp_path / "findings-check.csv"
    fill(path, 90)
    decision = test2.decide(test2.read_checks(path))
    assert (decision.correct, decision.checked, decision.share) == (90, 100, 0.9) and decision.read_all is True
    assert decision.low == pytest.approx(0.8256, abs=1e-3) and decision.high == pytest.approx(0.9448, abs=1e-3)
    fill(path, 89)
    below = test2.decide(test2.read_checks(path))
    assert below.share == 0.89 and below.read_all is False  # the bar is 90% of the findings checked
    out = tmp_path / "narrative-decision.json"
    test2.write_decision(out, decision, run=RUN, batch_run=BATCH, sheet_sha256=SHA)
    record = json.loads(out.read_text())
    assert record["decision"] == "read all" and record["correct"] == 90 and record["checked"] == 100
    assert record["model"] == "claude-haiku-5-5" and record["prompt_version"] == "narrative-v1" and record["run"] == RUN
    test2.write_decision(out, below, run=RUN, batch_run=BATCH, sheet_sha256=SHA, replace=True)
    assert json.loads(out.read_text())["decision"] == "stop"
    assert findings.read_all_decided(out) is None  # stop
    test2.write_decision(out, decision, run=RUN, batch_run=BATCH, sheet_sha256=SHA, replace=True)
    assert findings.read_all_decided(out)["run"] == RUN
    assert findings.read_all_decided(tmp_path / "absent.json") is None


def test_a_second_decision_needs_replace_and_records_the_batch_run_and_the_sheet(tmp_path):
    path = tmp_path / "findings-check.csv"
    fill(path, 90)
    decision = test2.decide(test2.read_checks(path))
    out = tmp_path / "narrative-decision.json"
    sha = test2.sheet_checksum(path)
    test2.write_decision(out, decision, run=RUN, batch_run=BATCH, sheet_sha256=sha)
    record = json.loads(out.read_text())
    assert (record["batch_run"], record["sheet_sha256"], record["prompt_version"]) == (BATCH, sha, "narrative-v1")
    assert len(sha) == 64 and sha == test2.sheet_checksum(path)
    fill(path, 50)  # another sheet, another decision
    other = test2.decide(test2.read_checks(path))
    before = out.read_text()
    with pytest.raises(test2.DecisionExists):
        test2.write_decision(out, other, run=RUN, batch_run=BATCH, sheet_sha256=test2.sheet_checksum(path))
    assert out.read_text() == before  # not overwritten
    test2.write_decision(out, other, run=RUN, batch_run=BATCH, sheet_sha256=test2.sheet_checksum(path), replace=True)
    assert json.loads(out.read_text())["decision"] == "stop"


def test_a_sheet_of_another_prompt_version_or_other_findings_is_refused(tmp_path, monkeypatch):
    kept = made_up(per_type=30)
    path = tmp_path / "findings-check.csv"
    rows = test2.sheet_rows(kept)
    for row in rows:
        row["correct"] = "yes"
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=test2.SHEET_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    assert len(test2.read_checks(path, kept)) == 120  # this sheet is for these readings
    monkeypatch.setattr(narratives, "VERSION", "narrative-v2")
    with pytest.raises(test2.SheetStale):
        test2.read_checks(path, kept)  # a v1 sheet under v2
    monkeypatch.undo()
    with pytest.raises(test2.SheetStale):
        test2.read_checks(path, dict(list(kept.items())[:3]))  # findings the readings no longer hold


def test_a_decision_without_a_prompt_version_or_with_broken_json_does_not_open_the_gate(tmp_path, caplog):
    bare = tmp_path / "bare.json"
    bare.write_text(json.dumps({"decision": "read all", "run": RUN}))
    assert findings.read_all_decided(bare) is None
    broken = tmp_path / "broken.json"
    broken.write_text('{"decision": "read all", ')
    with caplog.at_level("WARNING"):
        assert findings.read_all_decided(broken) is None
    assert "broken.json" in caplog.text


def test_a_sheet_that_is_not_all_checked_gives_no_decision(tmp_path):
    path = tmp_path / "findings-check.csv"
    fill(path, 50)
    text = path.read_text().replace(",yes,", ",,", 1)
    path.write_text(text)
    with pytest.raises(test2.SheetIncomplete, match="1 of 100"):
        test2.read_checks(path)
    path.write_text(text.replace(",,\n", ",maybe,\n", 1))
    with pytest.raises(test2.BadCheck):
        test2.read_checks(path)
    empty = tmp_path / "none.csv"
    test2.write_sheet(empty, [])
    with pytest.raises(test2.SheetIncomplete):
        test2.read_checks(empty)


def test_test_2_scores_the_first_reading_and_reports_first_pass_failures(tmp_path):
    from test_extract_narratives import LONG, LONG_TEXT, Replies

    (iri,) = three("q")[0][:1]
    bad = reading([("contributing_condition", LONG)], category="CORROSION FAILURE", incident=iri)
    fixed = reading([("contributing_condition", "Crews found wall loss.")], category="EXCAVATION DAMAGE",
                    detail="EXCAVATION DAMAGE BY THIRD PARTY", incident=iri)
    client = client_for(NarrativeBatches({iri: bad}), Replies(fixed).create)
    narratives.extract(client, [iri], {iri: LONG_TEXT}, purpose="narrative-pilot", poll_seconds=0)
    extraction = narratives.cached_readings([iri], {iri: LONG_TEXT})
    result = test2.run(extraction, {iri: "CORROSION FAILURE"}, 1)
    assert result.scores["CORROSION FAILURE"].f1 == 1.0  # the first cause, not the second try's
    assert (result.first_failed, result.reasked) == (1, 1)
    assert result.stats.by_type == {"contributing_condition": 1}  # the findings are the re-asked ones
    assert "1 first-pass failures" in test2.render(result) and "1 re-asks" in test2.render(result)


def test_the_report_holds_counts_and_scores_only(tmp_path):
    result = test2.Test2Result(narratives=3, stats=test2.finding_stats(made_up(per_type=1)),
                               scores=test2.f1_per_category({"a": "CORROSION FAILURE"}, {"a": "CORROSION FAILURE"}),
                               compared=1, dropped=2, missing=0, name_candidates=0, decision=None)
    report = test2.render(result)
    assert "narrative-v1" in report and "no hand check yet" in report.lower() and "sentence number" not in report
    decided = test2.render(test2.Test2Result(**{**result.__dict__, "decision": test2.decide([True] * 9 + [False])}))
    assert "read all" in decided and "90" in decided
    assert "point estimate" in decided and "24 checked per type" in decided and "interval" in decided
    assert "first-pass failures" in report and "re-asks" in report


# --- findings in the build, only with the decision ---

def facts_and_run(tiny_facts):
    """tiny_facts' first incident, read by a stand-in pilot: its coded cause is MATERIAL FAILURE OF PIPE OR WELD."""
    iri = tiny_facts.incidents[0].iri
    text = TEXT
    batch = NarrativeBatches({iri: reading([("action_taken", "The line was shut in and repaired."),
                                            ("missed_by_inspection", "Crews found wall loss under the coating")],
                                           category="CORROSION FAILURE", detail="EXTERNAL CORROSION", incident=iri)})
    narratives.extract(client_for(batch), [iri], {iri: text}, purpose="narrative-pilot", poll_seconds=0)
    return iri, {iri: text}


def decided(tmp_path, decision="read all"):
    path = tmp_path / "narrative-decision.json"
    path.write_text(json.dumps({"decision": decision, "run": RUN, "model": "claude-haiku-5-5",
                                "prompt_version": "narrative-v1"}))
    return path


def test_no_findings_reach_the_build_without_the_decision(tiny_facts, tmp_path):
    _, texts = facts_and_run(tiny_facts)
    stale = tmp_path / "stale.json"
    stale.write_text(json.dumps({"decision": "read all", "prompt_version": "narrative-v0", "run": RUN}))
    for path in (tmp_path / "absent.json", decided(tmp_path, "stop"), stale):  # a decision for another prompt: none
        assert findings.build_findings(tiny_facts, texts, path) == ([], [])
    facts = tiny_facts.model_copy(update={"findings": [], "readings": []})
    graph = to_graph(facts)
    assert not list(graph.subject_objects(KG.hasFinding)) and not list(graph.subject_objects(KG.readCauseCategory))
    nodes, rels = to_rows(facts, {}, MAPPING)
    assert nodes["Finding"] == [] and rels["HAS_FINDING"] == []
    assert all("read_cause_category" not in row or row["read_cause_category"] is None for row in nodes["Incident"])


def test_findings_reach_the_graph_with_provenance(tiny_facts, tmp_path):
    iri, texts = facts_and_run(tiny_facts)
    found, read = findings.build_findings(tiny_facts, texts, decided(tmp_path))
    assert [(f.type, f.iri) for f in found] == [("action_taken", f"{iri}/finding/narrative-v1/0"),
                                                ("missed_by_inspection", f"{iri}/finding/narrative-v1/1")]
    assert all(texts[iri][f.start:f.end].lower() == f.quote.lower() for f in found)
    batch = narratives.cached_readings([iri], texts).batch_run[iri]  # the extraction's batch, not the decision's run
    assert batch and batch != RUN
    assert all((f.run, f.model, f.prompt_version) == (batch, "claude-haiku-5-5", "narrative-v1") for f in found)
    # the model read CORROSION FAILURE; PHMSA coded MATERIAL FAILURE: the reading is kept as read
    assert [(r.incident_iri, r.category) for r in read] == [(iri, "CORROSION FAILURE")]
    facts = tiny_facts.model_copy(update={"findings": found, "readings": read})
    graph = to_graph(facts)
    first = URIRef(found[0].iri)
    assert (URIRef(iri), KG.hasFinding, first) in graph and (first, RDF.type, KG.Finding) in graph
    assert graph.value(first, KG.findingType) == KG.ActionTaken
    assert (graph.value(first, KG.start).toPython(), graph.value(first, KG.end).toPython()) == (found[0].start, found[0].end)
    assert graph.value(first, KG.quote).toPython() == found[0].quote
    assert graph.value(URIRef(iri), KG.readCauseCategory).toPython() == "CORROSION FAILURE"
    assert graph.value(URIRef(iri), KG.hasCause) is not None  # the coded cause stays beside the reading
    run_gate(graph, config.SHAPES_FILE)
    names = {graph_name(str(s), str(p)) for s, p, o in graph if str(p) in {str(KG.hasFinding), str(KG.readCauseCategory),
                                                                          str(KG.quote)}}
    assert names == {"extraction"} and graph_name(found[0].iri, str(RDF.type)) == "extraction"
    activity = URIRef(run_iri(batch))
    assert graph.value(first, PROV.wasGeneratedBy) == activity and (activity, RDF.type, PROV.Activity) in graph
    agent = graph.value(activity, PROV.wasAssociatedWith)
    assert "claude-haiku-5-5" in str(agent) and (agent, RDF.type, PROV.SoftwareAgent) in graph
    assert graph.value(activity, KG.promptVersion).toPython() == "narrative-v1"
    files = write_graphs(graph, load_snapshot(), "b1", tmp_path)
    assert files["extraction"]["iri"] == config.GRAPH + "extraction/narrative-v1" and files["extraction"]["triples"] > 0
    provenance = Graph().parse(tmp_path / files["provenance"]["file"])
    graph_iri = URIRef(files["extraction"]["iri"])
    assert (graph_iri, PROV.wasGeneratedBy, None) in provenance
    assert "claude-haiku-5-5" in str(provenance.value(graph_iri, PROV.wasAttributedTo))  # the model decided, not PHMSA
    assert (graph_iri, PROV.wasDerivedFrom, None) in provenance
    extraction = Graph().parse(tmp_path / files["extraction"]["file"])
    assert (URIRef(iri), KG.hasFinding, first) in extraction
    core = Graph().parse(tmp_path / files["phmsa-incidents"]["file"])
    assert (URIRef(iri), KG.hasFinding, None) not in core and (None, KG.quote, None) not in core
    # without findings the graph exists and is empty
    empty = write_graphs(to_graph(tiny_facts), load_snapshot(), "b2", tmp_path / "empty")
    assert empty["extraction"]["triples"] == 0


def test_a_finding_the_shapes_refuse_stops_the_gate(tiny_facts, tmp_path):
    _, texts = facts_and_run(tiny_facts)
    found, read = findings.build_findings(tiny_facts, texts, decided(tmp_path))
    broken = found[0].model_copy(update={"start": 9, "end": 9})
    graph = to_graph(tiny_facts.model_copy(update={"findings": [broken], "readings": read}))
    with pytest.raises(GateFailed):
        run_gate(graph, config.SHAPES_FILE)


def test_the_reading_is_stored_in_the_coded_files_own_name_for_other(tiny_facts, tmp_path):
    from phmsa_kg.facts.models import Cause
    from phmsa_kg.ids import cause_iri

    top = cause_iri("OTHER ACCIDENT CAUSE")
    facts = tiny_facts.model_copy(deep=True)
    facts.causes += [Cause(iri=top, label="OTHER ACCIDENT CAUSE"),
                     Cause(iri=cause_iri("OTHER ACCIDENT CAUSE", "UNKNOWN"), label="UNKNOWN", broader_iri=top)]
    facts.incidents[0].cause_iri = cause_iri("OTHER ACCIDENT CAUSE", "UNKNOWN")
    iri = facts.incidents[0].iri
    batch = NarrativeBatches({iri: reading([], category="OTHER INCIDENT CAUSE", detail="UNKNOWN", incident=iri)})
    narratives.extract(client_for(batch), [iri], {iri: TEXT}, purpose="narrative-pilot", poll_seconds=0)
    _, read = findings.build_findings(facts, {iri: TEXT}, decided(tmp_path))
    assert read[0].category == "OTHER ACCIDENT CAUSE"  # so the code-computed flag sees agreement


def test_the_rows_hold_what_narrative_evidence_reads(tiny_facts, tmp_path):
    iri, texts = facts_and_run(tiny_facts)
    found, read = findings.build_findings(tiny_facts, texts, decided(tmp_path))
    nodes, rels = to_rows(tiny_facts.model_copy(update={"findings": found, "readings": read}), {}, MAPPING)
    assert {k: v for k, v in nodes["Finding"][0].items() if k != "source"} == {
        "iri": found[0].iri, "type": "action_taken", "quote": found[0].quote, "start": found[0].start,
        "end": found[0].end}
    assert nodes["Finding"][0]["source"] == "extraction" == MAPPING["sources"]["Finding"]
    assert rels["HAS_FINDING"] == [{"from": iri, "to": f.iri} for f in found]
    assert MAPPING["endpoints"]["HAS_FINDING"] == ["Incident", "Finding"]
    row = next(r for r in nodes["Incident"] if r["iri"] == iri)
    other = next(r for r in nodes["Incident"] if r["iri"] != iri)
    assert row["read_cause_category"] == "CORROSION FAILURE" and other["read_cause_category"] is None


@pytest.mark.neo4j
def test_narrative_evidence_shows_the_reading_and_findings_only_with_the_decision(neo4j_driver, tiny_facts, tmp_path):
    from phmsa_kg.facts.chunks import narrative_chunks
    from phmsa_kg.mcp_server.server import build_server

    iri, texts = facts_and_run(tiny_facts)
    chunks = narrative_chunks(iri, TEXT)

    def evidence_after(facts):
        neo4j_driver.execute_query("MATCH (n) WHERE NOT n:Investigation DETACH DELETE n")
        nodes, rels = to_rows(facts, {}, MAPPING, chunks)
        load(nodes, rels, neo4j_driver, MAPPING)
        return call(build_server(neo4j_driver), "narrative_evidence", {"incident": iri}).structured_content["values"]

    without = evidence_after(tiny_facts)  # no decision: nothing was read into the build
    assert without["findings"] == [] and "read_cause_category" not in without
    assert without["reading_disagrees_with_code"] is None
    found, read = findings.build_findings(tiny_facts, texts, decided(tmp_path))
    with_decision = evidence_after(tiny_facts.model_copy(update={"findings": found, "readings": read}))
    assert with_decision["read_cause_category"] == "CORROSION FAILURE"
    assert with_decision["coded_cause"]["category"] == "MATERIAL FAILURE OF PIPE OR WELD"
    assert with_decision["reading_disagrees_with_code"] is True  # computed in code, never asked of the model
    assert [(f["type"], f["start"], f["end"]) for f in with_decision["findings"]] == sorted(
        [(f.type, f.start, f.end) for f in found], key=lambda row: row[1])
    assert all(f["quote"] for f in with_decision["findings"])


# --- the commands ---

def test_eval_test2_writes_a_sheet_then_a_report_and_a_decision_without_text(tmp_path, monkeypatch, capsys):
    from phmsa_kg import cli

    iris, texts = three("e")
    batch = NarrativeBatches({iri: reading([("action_taken", "The line was shut in and repaired.")], incident=iri)
                              for iri in iris})
    narratives.extract(client_for(batch), iris, texts, purpose="narrative-pilot", poll_seconds=0)
    monkeypatch.setattr(narratives, "pilot_iris", lambda path=None: iris)
    monkeypatch.setattr(narratives, "texts_for", lambda wanted=None, raw_dir=None: dict(texts))
    monkeypatch.setattr(test2, "coded_categories", lambda iris_: {iri: "CORROSION FAILURE" for iri in iris_})
    monkeypatch.setattr(config, "FINDINGS_CHECK_FILE", tmp_path / "findings-check.csv")
    monkeypatch.setattr(config, "NARRATIVE_DECISION_FILE", tmp_path / "narrative-decision.json")
    monkeypatch.setattr(test2, "REPORT_FILE", tmp_path / "report.md")
    assert cli.main(["eval", "test2", "--sheet"]) == 0 and "Wrote 3 findings" in capsys.readouterr().out
    assert cli.main(["eval", "test2"]) == 0  # a blank sheet: scores and counts, no decision
    out = capsys.readouterr().out
    assert "F1" in out and "The line was shut" not in out
    assert not (tmp_path / "narrative-decision.json").exists()
    assert "no hand check yet" in (tmp_path / "report.md").read_text().lower()
    rows = list(csv.DictReader((tmp_path / "findings-check.csv").open()))
    with (tmp_path / "findings-check.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=test2.SHEET_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows({**row, "correct": "yes"} for row in rows)
    assert cli.main(["eval", "test2"]) == 0
    assert json.loads((tmp_path / "narrative-decision.json").read_text())["decision"] == "read all"
    report = (tmp_path / "report.md").read_text()
    assert "read all" in report and "The line was shut" not in report and "http" not in report
    record = json.loads((tmp_path / "narrative-decision.json").read_text())
    assert record["batch_run"] and record["sheet_sha256"] == test2.sheet_checksum(tmp_path / "findings-check.csv")
    assert cli.main(["eval", "test2"]) == 0  # the same sheet again: the same decision, nothing overwritten
    with (tmp_path / "findings-check.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=test2.SHEET_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows({**row, "correct": "no"} for row in rows)
    assert cli.main(["eval", "test2"]) == 1 and "--replace" in capsys.readouterr().err
    assert json.loads((tmp_path / "narrative-decision.json").read_text())["decision"] == "read all"
    assert cli.main(["eval", "test2", "--replace"]) == 0
    assert json.loads((tmp_path / "narrative-decision.json").read_text())["decision"] == "stop"
