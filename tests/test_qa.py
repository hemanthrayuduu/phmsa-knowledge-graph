"""Test 6's scaffolding: the 80 questions, the gold answers pinned to one build, the vector baseline and the harness.
Everything but the `neo4j` and `llm` tests runs on stand-ins: no test calls the network."""

import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from phmsa_kg import config
from phmsa_kg.agents.brief import Answer, AnswerDraft, AnswerResult, Claim
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.embed import StubEmbedder
from phmsa_kg.evaluation import baseline, qa
from phmsa_kg.llm import spend

KINDS = {"list", "number", "yes_no", "ranking"}


def question(qid="cq1-01", cq=1, kind="list", text="Which sections does 49 CFR 195.551 refer to?", **gold):
    return qa.Question(id=qid, cq=cq, question=text, kind=kind,
                       gold=qa.GoldQuery(query=gold.get("query", "cq1-refers-to.cypher"), params=gold.get("params", {})))


def gold_file(build="all-20261116T043705Z", **answers):
    return {"build": build, "neo4j": {"build": build, "loaded_at": "t"}, "checksums": {"lookalikes": "a"},
            "questions": {qid: {"kind": kind, "items": items, "value": value}
                          for qid, (kind, items, value) in answers.items()}}


# --- the question file ---

def test_questions_file():
    questions = qa.load_questions()
    assert len(questions) == 80
    ids = [q.id for q in questions]
    assert len(set(ids)) == 80
    for cq in range(1, 9):
        assert sum(q.cq == cq for q in questions) == 10
    for q in questions:
        assert q.kind in KINDS
        assert q.review in ("pending", "keep", "fix", "drop")  # pending until the maintainer keeps, fixes or drops it
        assert (qa.QUERIES_DIR / q.gold.query).is_file(), q.gold.query
        assert q.id.startswith(f"cq{q.cq}-")
    assert all(q.gold.params is not None for q in questions)


def test_no_question_mentions_the_answer_key():
    for q in qa.load_questions():
        assert not re.search(r"flag|SIGNIFICANT|phmsaSignificant|answer key", q.question), q.id
    for path in qa.QUERIES_DIR.iterdir():
        assert "phmsa_significant" not in path.read_text().lower(), path.name


def test_questions_are_one_short_line_each():
    for q in qa.load_questions():
        assert len(q.question) < 400, q.id  # no narrative is ever pasted into a question
        assert "\n" not in q.question


def test_cq7_questions_ask_for_a_cause_and_score_only_the_label():
    cq7 = [q for q in qa.load_questions() if q.cq == 7]
    assert {q.kind for q in cq7} == {"list"}
    assert all("cause" in q.question.lower() and "narrative" in q.question.lower() for q in cq7)
    assert all(q.gold.evidence and (qa.QUERIES_DIR / q.gold.evidence).is_file() for q in cq7)
    assert not any("iri" in q.question.lower() for q in cq7)  # the chunk's IRI is no part of the answer
    pinned = json.loads(qa.GOLD_FILE.read_text())["questions"] if qa.GOLD_FILE.exists() else {}
    for q in cq7:
        if q.id in pinned:
            assert len(pinned[q.id]["items"]) == 1 and "/narrative/" not in pinned[q.id]["items"][0]
            assert pinned[q.id]["evidence"] and all("/narrative/" in e for e in pinned[q.id]["evidence"])


def test_every_rate_question_states_its_precision():
    rates = [q for q in qa.load_questions() if q.cq == 4 and q.gold.query.endswith("-rate.cypher")]
    assert len(rates) == 5
    for q in rates:
        assert q.kind == "number" and q.gold.places == 3 and "three decimal places" in q.question, q.id
    assert all(q.gold.places is None for q in qa.load_questions() if q not in rates)


def test_a_ranking_is_only_drafted_where_the_kth_and_the_next_differ():
    from phmsa_kg.evaluation import drafting

    rows = [5, 4, 4, 2]
    assert [k for k in (1, 2, 3) if drafting.clear_at(rows, k)] == [1, 3]
    assert not drafting.clear_at([3], 1) or drafting.clear_at([3, 2], 1)  # fewer than k+1 rows: no top k to tell
    assert not drafting.clear_at([3], 1)


def test_the_dev_subset_is_two_questions_for_each_cq_chosen_by_hash():
    questions = qa.load_questions()
    dev = qa.dev_subset(questions)
    assert len(dev) == 16
    assert [sum(q.cq == cq for q in dev) for cq in range(1, 9)] == [2] * 8
    assert [q.id for q in dev] == [q.id for q in qa.dev_subset(list(reversed(questions)))]  # not by position
    assert {q.id for q in dev} <= {q.id for q in questions}


def test_drafting_is_deterministic_and_by_seed(monkeypatch):
    from phmsa_kg.evaluation import drafting

    first = drafting.pick(list(range(100)), 5, "x", seed=1)
    assert first == drafting.pick(list(range(100)), 5, "x", seed=1)
    assert first != drafting.pick(list(range(100)), 5, "x", seed=2)
    assert first != drafting.pick(list(range(100)), 5, "y", seed=1)


# --- gold answers ---

class FakeSession:
    def __init__(self, driver):
        self.driver = driver

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query, parameters=None, **kwargs):
        self.driver.queries.append((query, parameters))
        return self.driver.rows(query, parameters)


class FakeDriver:
    def __init__(self, rows):
        self.rows = rows if callable(rows) else (lambda query, parameters: rows)
        self.queries = []

    def session(self):
        return FakeSession(self)


def test_gold_is_reduced_from_rows_by_kind(tmp_path):
    (tmp_path / "q.cypher").write_text("RETURN 1")

    def gold_of(kind, rows):
        return qa.compute_gold(FakeDriver(rows), question(kind=kind, query="q.cypher", params={"a": 1}), tmp_path)

    assert gold_of("list", [{"item": "b"}, {"item": "a"}, {"item": "b"}]) == {"kind": "list", "items": ["a", "b"],
                                                                              "value": None}
    assert gold_of("ranking", [{"item": 7}, {"item": 3}]) == {"kind": "ranking", "items": ["7", "3"], "value": None}
    assert gold_of("number", [{"value": 12}]) == {"kind": "number", "items": [], "value": 12}
    assert gold_of("yes_no", [{"value": True}]) == {"kind": "yes_no", "items": [], "value": True}
    for kind, rows in (("list", []), ("ranking", []), ("number", []), ("number", [{"value": None}]),
                       ("yes_no", [{"value": None}])):
        with pytest.raises(qa.GoldError):
            gold_of(kind, rows)


def test_cq7_gold_scores_the_cause_and_keeps_the_chunk_iris_as_evidence(tmp_path):
    (tmp_path / "cause.cypher").write_text("CAUSE")
    (tmp_path / "chunks.cypher").write_text("CHUNKS")
    driver = FakeDriver(lambda query, parameters: [{"item": "A CAUSE"}] if query == "CAUSE" else
                        [{"item": "https://x/narrative/0"}, {"item": "https://x/narrative/1"}])
    q = qa.Question(id="cq7-01", cq=7, question="q", kind="list",
                    gold=qa.GoldQuery(query="cause.cypher", params={}, evidence="chunks.cypher"))
    assert qa.compute_gold(driver, q, tmp_path) == {"kind": "list", "items": ["A CAUSE"], "value": None,
                                                    "evidence": ["https://x/narrative/0", "https://x/narrative/1"]}


def test_a_rate_question_pins_its_stated_precision(tmp_path):
    (tmp_path / "q.cypher").write_text("RETURN 1")
    q = qa.Question(id="cq4-01", cq=4, question="q", kind="number",
                    gold=qa.GoldQuery(query="q.cypher", params={}, places=3))
    assert qa.compute_gold(FakeDriver([{"value": 0.1782}]), q, tmp_path) == {"kind": "number", "items": [],
                                                                            "value": 0.1782, "places": 3}


def test_the_gold_query_runs_with_its_parameters(tmp_path):
    (tmp_path / "q.cypher").write_text("MATCH (n) WHERE n.x = $a RETURN n")
    driver = FakeDriver([{"item": "z"}])
    qa.compute_gold(driver, question(kind="list", query="q.cypher", params={"a": 5}), tmp_path)
    assert driver.queries == [("MATCH (n) WHERE n.x = $a RETURN n", {"a": 5})]


def state(build="all-20261116T043705Z", checksum="a", loaded_at="t"):
    return {"build": build, "loaded_at": loaded_at, "checksums": {"lookalikes": checksum}}


def test_a_run_refuses_a_different_build(tmp_path, monkeypatch):
    monkeypatch.setattr(qa, "current_state", lambda driver: state(build="all-20261120T000000Z"))
    gold = gold_file(**{"cq1-01": ("list", ["a"], None)})
    ran = []

    async def answer(text, run_id):
        ran.append(text)

    with pytest.raises(qa.WrongBuild, match="all-20261120T000000Z"):
        qa.run("vector", [question()], driver=object(), gold=gold, answer=answer, out=tmp_path / "r.jsonl")
    assert ran == [] and not (tmp_path / "r.jsonl").exists()
    monkeypatch.setattr(qa, "current_state", lambda driver: state(checksum="b"))  # same build, other look-alikes
    with pytest.raises(qa.WrongBuild, match="lookalikes"):
        qa.run("vector", [question()], driver=object(), gold=gold, answer=answer, out=tmp_path / "r.jsonl")
    assert ran == []


def test_a_reload_under_the_same_build_id_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(qa, "current_state", lambda driver: state(loaded_at="2026-11-16T07:00:00Z"))
    gold = gold_file(**{"cq1-01": ("list", ["a"], None)})  # pinned with loaded_at "t"
    ran = []

    async def answer(text, run_id):
        ran.append(text)

    with pytest.raises(qa.WrongBuild, match="loaded"):
        qa.run("vector", [question()], driver=object(), gold=gold, answer=answer, out=tmp_path / "r.jsonl")
    assert ran == []
    monkeypatch.setattr(qa, "current_state", lambda driver: state())
    qa.check_pinned(object(), gold)  # the same load passes


def test_pinning_sets_review_pending_for_questions_whose_gold_changed(tmp_path, monkeypatch):
    gold_path, questions_path = tmp_path / "gold.json", tmp_path / "questions.jsonl"
    questions = [question("cq1-01"), question("cq1-02")]
    answers = {"cq1-01": ["a"], "cq1-02": ["b"]}
    monkeypatch.setattr(qa, "compute_gold", lambda driver, q, queries_dir=None: {"kind": "list",
                                                                                  "items": answers[q.id], "value": None})
    monkeypatch.setattr(qa, "current_state", lambda driver: state())
    qa.pin(object(), questions, gold_path, questions_path)
    for q in questions:
        q.review = "keep"
    qa.write_questions(questions, questions_path)
    answers["cq1-02"] = ["c"]
    report = qa.pin(object(), questions, gold_path, questions_path)
    assert report.changed == ["cq1-02"]
    assert {q.id: q.review for q in qa.load_questions(questions_path)} == {"cq1-01": "keep", "cq1-02": "pending"}
    assert any("pending" in line for line in report.lines())


def test_pin_writes_the_gold_and_reports_what_changed(tmp_path, monkeypatch):
    gold_path = tmp_path / "gold.json"
    questions = [question("cq1-01"), question("cq1-02"), question("cq1-03")]
    answers = {"cq1-01": ["a"], "cq1-02": ["b"], "cq1-03": ["c"]}
    monkeypatch.setattr(qa, "compute_gold", lambda driver, q, queries_dir=None: {"kind": "list",
                                                                                  "items": answers[q.id], "value": None})
    monkeypatch.setattr(qa, "current_state", lambda driver: state())
    first = qa.pin(object(), questions, gold_path)
    assert first.added == ["cq1-01", "cq1-02", "cq1-03"] and first.changed == [] and first.build_changed is None
    written = json.loads(gold_path.read_text())
    assert written["build"] == "all-20261116T043705Z" and set(written["questions"]) == set(answers)
    assert written["checksums"] == {"lookalikes": "a"} and written["neo4j"]["loaded_at"] == "t"

    monkeypatch.setattr(qa, "current_state", lambda driver: state(build="all-20261117T000000Z", checksum="b"))
    answers["cq1-02"] = ["b", "bb"]  # a rebuild shifted one answer
    second = qa.pin(object(), questions, gold_path)
    assert second.changed == ["cq1-02"] and second.added == [] and second.removed == []
    assert second.build_changed == ("all-20261116T043705Z", "all-20261117T000000Z")
    assert "cq1-02" in second.lines()[1] and "all-20261117T000000Z" in second.lines()[0]
    assert json.loads(gold_path.read_text())["build"] == "all-20261117T000000Z"

    third = qa.pin(object(), questions[:2], gold_path)
    assert third.removed == ["cq1-03"] and third.changed == []


def test_prune_keeps_the_pinned_build(tmp_path, monkeypatch):
    from phmsa_kg.prune import prune

    builds = tmp_path / "build"
    for name in ("all-20261116T043705Z", "all-20261117T000000Z", "all-20261118T000000Z"):
        (builds / name).mkdir(parents=True)
        (builds / name / "build.json").write_text("{}")
    (builds / "latest.txt").write_text("all-20261118T000000Z")
    monkeypatch.setattr(qa, "current_state", lambda driver: state())
    monkeypatch.setattr(qa, "compute_gold", lambda driver, q, queries_dir=None: {"kind": "list", "items": ["a"],
                                                                                  "value": None})
    qa.pin(object(), [question()], tmp_path / "gold.json")
    assert set(prune(builds, tmp_path / "gold.json")) == {"all-20261117T000000Z"}
    assert config.GOLD_FILE == qa.GOLD_FILE  # the file prune reads is the one pinning writes


# --- the vector baseline ---

CHUNKS = [{"iri": f"{config.ID}incident/hl/2010000{n}/narrative/0", "text": f"chunk text {n}", "score": 0.9 - n / 10,
           "index": "narrative_chunks"} for n in range(1, 4)] + [
    {"iri": f"{config.ID}cfr/49/195.452/c/chunk/0", "text": "rule text", "score": 0.5, "index": "rule_chunks"}]


def retrieval_driver(build="all-20261116T043705Z"):
    def rows(query, parameters):
        if "Build" in query:
            return [{"id": build}]
        return [row for row in CHUNKS if row["index"] == parameters["index"]][:parameters["k"]]

    return FakeDriver(rows)


class FakeClient:
    """Stands in for anthropic.AsyncAnthropic: the replies come in turn."""

    def __init__(self, replies):
        self.replies = iter(replies)
        self.calls = []
        self.messages = SimpleNamespace(create=self.create)

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        stop_reason, text = next(self.replies)
        usage = SimpleNamespace(input_tokens=3000, output_tokens=300)
        return SimpleNamespace(usage=usage, stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)])


def drafted(claims, result=None):
    result = result or AnswerResult(kind="list", items=[], value=None)
    return "end_turn", AnswerDraft(question="q", claims=claims, result=result, caveats=[]).model_dump_json()


def test_the_baseline_cites_only_retrieved_chunks():
    cited = Claim(text="A narrative chunk was retrieved.", evidence=["E1"])
    invented = Claim(text="Another narrative says so.", evidence=["E99"])
    client = FakeClient([drafted([cited, invented], AnswerResult(kind="list", items=[CHUNKS[0]["iri"]], value=None))])
    ledger = EvidenceLedger()

    answer = asyncio.run(baseline.vector_answer("Which narrative?", k=4, client=client, driver=retrieval_driver(),
                                                embedder=StubEmbedder(), ledger=ledger))
    ledger_seen = ledger.items

    assert isinstance(answer, Answer)
    assert [claim.text for claim in answer.claims] == ["A narrative chunk was retrieved."]
    assert any("E99" in removed for removed in answer.removed_claims)  # a citation of a chunk it wasn't given fails
    assert answer.build_id == "all-20261116T043705Z"
    assert [item.evidence_id for item in ledger_seen] == ["E1", "E2", "E3", "E4"]  # the retrieved chunks, nothing else
    assert ledger_seen[0].sources == [CHUNKS[0]["iri"]]
    assert {item.tool for item in ledger_seen} == {"vector_search"}
    (call,) = client.calls  # one model call
    assert call["output_config"]["effort"] == "medium" and call["output_config"]["format"]["type"] == "json_schema"
    assert "tools" not in call and not {"temperature", "top_p", "top_k", "tool_choice"} & set(call)
    assert call["messages"][-1]["role"] == "user"
    sent = json.dumps(call["messages"])
    assert "E1" in sent and "E4" in sent and "E5" not in sent  # k chunks, no more


def test_the_baseline_takes_the_nearest_from_both_indexes():
    driver = retrieval_driver()
    client = FakeClient([drafted([])])
    ledger = EvidenceLedger()
    asyncio.run(baseline.vector_answer("q", k=2, client=client, driver=driver, embedder=StubEmbedder(),
                                       ledger=ledger))
    indexes = {p["index"] for _, p in driver.queries if p and "index" in p}
    assert indexes == {"narrative_chunks", "rule_chunks"}
    assert len(ledger.items) == 2
    scores = [item.values["score"] for item in ledger.items]
    assert scores == sorted(scores, reverse=True)


def test_a_baseline_reply_that_does_not_fit_fails_after_the_call_is_logged():
    from phmsa_kg.agents.single import AgentFailed

    client = FakeClient([("end_turn", '{"question": "q"}')])
    with pytest.raises(AgentFailed):
        asyncio.run(baseline.vector_answer("q", client=client, driver=retrieval_driver(), embedder=StubEmbedder()))
    entries = [json.loads(line) for line in spend.USAGE_LOG.read_text().splitlines()]
    assert [e["purpose"] for e in entries if "kind" not in e] == ["qa"]


def test_the_baseline_prompt_is_a_versioned_file():
    assert baseline.VERSION == "baseline-v1"
    assert (baseline.PROMPTS / "baseline-v1.md").read_text().strip()


# --- the hybrid baseline ---

NARRATIVE_DOCS = [{"iri": row["iri"], "text": row["text"], "report": f"2010000{n}", "system": "hl",
                   "date": f"2010-01-0{n}", "state": "TX", "operator": f"ACME PIPE {n}", "operator_id": 100 + n}
                  for n, row in enumerate(CHUNKS[:3], 1)]
RULE_DOCS = [{"iri": CHUNKS[3]["iri"], "text": "rule text", "section": "195.452",
              "title": "Pipeline integrity management.", "paragraph": f"{config.ID}cfr/49/195.452/c"}]


def hybrid_driver():
    def rows(query, parameters):
        if "Build" in query:
            return [{"id": "all-20261116T043705Z"}]
        if "REPORTED_BY" in query:
            return NARRATIVE_DOCS
        if "HAS_TEXT" in query:
            return RULE_DOCS
        return [row for row in CHUNKS if row["index"] == parameters["index"]][:parameters["k"]]

    return FakeDriver(rows)


def test_the_hybrid_baseline_fuses_keyword_and_vector_rankings_and_shows_each_chunks_header():
    client = FakeClient([drafted([])])
    ledger = EvidenceLedger()
    asyncio.run(baseline.hybrid_answer("Tell me about 20100003", k=2, client=client, driver=hybrid_driver(),
                                       embedder=StubEmbedder(), ledger=ledger))
    # the keyword search finds only the third narrative; the vector search ranks it third: together it comes first
    assert [item.sources for item in ledger.items] == [[CHUNKS[2]["iri"]], [CHUNKS[0]["iri"]]]
    assert {item.tool for item in ledger.items} == {"hybrid_search"}
    assert ledger.items[0].values["text"] == ("Incident report 20100003, hazardous liquid, reported by ACME PIPE 3 "
                                              "(operator ID 103) for 2010-01-03 in TX.\nchunk text 3")
    assert ledger.items[0].values["report_number"] == "20100003" and ledger.items[0].values["operator_id"] == 103
    assert ledger.items[0].values["date"] == "2010-01-03"  # so a claim can cite them: no digits come from a sentence
    (call,) = client.calls
    assert "keyword search" in call["system"][0]["text"] and call["output_config"]["effort"] == "medium"


def test_a_rule_chunks_header_names_its_section_title_and_paragraph():
    assert baseline.rule_header(RULE_DOCS[0]) == "49 CFR 195.452 Pipeline integrity management, paragraph (c)."
    assert baseline.rule_header({**RULE_DOCS[0], "paragraph": f"{config.ID}cfr/49/195.452"}) == (
        "49 CFR 195.452 Pipeline integrity management.")


def test_a_hybrid_run_loads_the_corpus_once(tmp_path, monkeypatch):
    monkeypatch.setattr(qa, "current_state", lambda driver: state())
    gold = gold_file(**{"cq1-01": ("list", ["a"], None), "cq1-02": ("list", ["a"], None)})
    driver = hybrid_driver()
    out = qa.run("hybrid", [question("cq1-01"), question("cq1-02")], driver=driver, gold=gold,
                 client=FakeClient([drafted([]), drafted([])]), embedder=StubEmbedder(), out=tmp_path / "r.jsonl")
    lines = [json.loads(line) for line in out.read_text().splitlines()]
    assert [line["setup"] for line in lines] == ["hybrid", "hybrid"] and all(not line["error"] for line in lines)
    assert sum("REPORTED_BY" in query for query, _ in driver.queries) == 1
    assert "chunk text" not in out.read_text()


def test_the_hybrid_prompt_is_a_versioned_file():
    assert baseline.HYBRID_VERSION == "hybrid-v1" and "hybrid" in qa.SETUPS
    assert (baseline.PROMPTS / "hybrid-v1.md").read_text().strip()


# --- the harness ---

def test_runs_record_cost_and_latency(tmp_path, monkeypatch):
    monkeypatch.setattr(qa, "current_state", lambda driver: state())
    gold = gold_file(**{"cq1-01": ("list", [CHUNKS[0]["iri"]], None), "cq1-02": ("list", ["zzz"], None)})
    right = Claim(text="A narrative chunk was retrieved.", evidence=["E1"])
    client = FakeClient([drafted([right], AnswerResult(kind="list", items=[CHUNKS[0]["iri"]], value=None)),
                         drafted([right], AnswerResult(kind="list", items=[CHUNKS[0]["iri"]], value=None))])
    out = tmp_path / "results.jsonl"

    path = qa.run("vector", [question("cq1-01"), question("cq1-02")], driver=retrieval_driver(), gold=gold,
                  client=client, embedder=StubEmbedder(), out=out)

    assert path == out
    first, second = [json.loads(line) for line in out.read_text().splitlines()]
    assert first["id"] == "cq1-01" and first["setup"] == "vector" and first["accuracy"] == 1.0
    assert second["accuracy"] == 0.0  # the answer's items aren't the gold
    logged = [e for e in spend.read_log(spend.USAGE_LOG) if "kind" not in e]
    assert {e["purpose"] for e in logged} == {"qa"}
    for line in (first, second):
        mine = [e["cost"] for e in logged if e["run_id"] == line["run_id"]]
        assert len(mine) == 1 and line["cost"] == pytest.approx(mine[0]) and line["cost"] > 0
        assert line["latency_s"] >= 0 and line["error"] is None and line["build_id"] == "all-20261116T043705Z"
    assert first["run_id"] != second["run_id"]
    assert "chunk text" not in out.read_text()  # no chunk text reaches a results file


def test_a_failed_question_is_recorded_and_the_run_goes_on(tmp_path, monkeypatch):
    from phmsa_kg.agents.single import AgentFailed

    monkeypatch.setattr(qa, "current_state", lambda driver: state())
    gold = gold_file(**{"cq1-01": ("list", ["a"], None), "cq1-02": ("list", ["a"], None)})

    async def answer(text, run_id):
        if "first" in text:
            raise AgentFailed("The writer stopped.")
        return Answer(question=text, claims=[], result=AnswerResult(kind="list", items=["a"], value=None), caveats=[],
                      as_of="2026-08-31", build_id="b")

    out = qa.run("single", [question("cq1-01", text="first?"), question("cq1-02", text="second?")],
                 driver=object(), gold=gold, answer=answer, out=tmp_path / "r.jsonl")

    first, second = [json.loads(line) for line in out.read_text().splitlines()]
    assert first["accuracy"] == 0.0 and "AgentFailed" in first["error"] and first["result"] is None
    assert second["accuracy"] == 1.0 and second["error"] is None


def test_repeated_errors_end_the_run_with_a_clear_message(tmp_path, monkeypatch):
    monkeypatch.setattr(qa, "current_state", lambda driver: state())
    questions = [question(f"cq1-{n:02d}", text=f"q{n}?") for n in range(1, 9)]
    gold = gold_file(**{q.id: ("list", ["a"], None) for q in questions})
    seen = []

    async def answer(text, run_id):
        seen.append(text)
        raise RuntimeError("the service is down")

    out = tmp_path / "r.jsonl"
    with pytest.raises(qa.RunAborted, match="5 questions in a row"):
        qa.run("single", questions, driver=object(), gold=gold, answer=answer, out=out)
    assert len(seen) == 5 and len(out.read_text().splitlines()) == 5  # what was tried stays recorded

    seen.clear()

    async def flaky(text, run_id):  # an error now and then doesn't stop a run
        seen.append(text)
        if len(seen) % 3:
            raise RuntimeError("one bad reply")
        return Answer(question=text, claims=[], result=AnswerResult(kind="list", items=["a"], value=None), caveats=[],
                      as_of="2026-08-31", build_id="b")

    assert qa.run("single", questions, driver=object(), gold=gold, answer=flaky, out=tmp_path / "r2.jsonl")
    assert len(seen) == 8


def test_the_spend_stop_ends_the_run_and_keeps_what_was_scored(tmp_path, monkeypatch):
    monkeypatch.setattr(qa, "current_state", lambda driver: state())
    gold = gold_file(**{"cq1-01": ("list", ["a"], None), "cq1-02": ("list", ["a"], None)})

    async def answer(text, run_id):
        if "second" in text:
            raise spend.BudgetExceeded("the qa ceiling")
        return Answer(question=text, claims=[], result=AnswerResult(kind="list", items=["a"], value=None), caveats=[],
                      as_of="2026-08-31", build_id="b")

    out = tmp_path / "r.jsonl"
    with pytest.raises(spend.BudgetExceeded):
        qa.run("multi", [question("cq1-01", text="first?"), question("cq1-02", text="second?")],
               driver=object(), gold=gold, answer=answer, out=out)
    assert [json.loads(line)["id"] for line in out.read_text().splitlines()] == ["cq1-01"]


def test_a_run_counts_against_the_qa_purpose_whatever_the_agents_call_it(tmp_path, monkeypatch):
    monkeypatch.setattr(qa, "current_state", lambda driver: state())
    gold = gold_file(**{"cq1-01": ("list", ["a"], None)})

    async def answer(text, run_id):  # an agent that logs its calls under its own purpose, as `single` does
        spend.guard(0.0, "investigation")
        spend.record(SimpleNamespace(input_tokens=1000, output_tokens=100), model="claude-haiku-5-5",
                     purpose="investigation", run_id=run_id)
        return Answer(question=text, claims=[], result=AnswerResult(kind="list", items=["a"], value=None), caveats=[],
                      as_of="2026-08-31", build_id="b")

    out = qa.run("single", [question()], driver=object(), gold=gold, answer=answer, out=tmp_path / "r.jsonl")
    (line,) = [json.loads(x) for x in out.read_text().splitlines()]
    assert {e["purpose"] for e in spend.read_log(spend.USAGE_LOG)} == {"qa"} and line["cost"] > 0


def test_the_qa_ceiling_applies_to_a_run(tmp_path, monkeypatch):
    monkeypatch.setattr(qa, "current_state", lambda driver: state())
    spend.record(SimpleNamespace(input_tokens=0, output_tokens=int(spend.CEILINGS["qa"] / 0.5e-6) + 10),
                 model="claude-haiku-5-5", purpose="qa", run_id="earlier")

    async def answer(text, run_id):
        spend.guard(0.001, "investigation")

    with pytest.raises(spend.BudgetExceeded, match="qa"):
        qa.run("single", [question()], driver=object(), gold=gold_file(**{"cq1-01": ("list", ["a"], None)}),
               answer=answer, out=tmp_path / "r.jsonl")


# --- the command ---

def test_the_eval_command_takes_a_setup_a_subset_and_pin(monkeypatch, capsys):
    from phmsa_kg import cli

    seen = {}
    monkeypatch.setattr(cli, "eval_qa_command", lambda args: seen.update(vars(args)) or 0)
    assert cli.main(["eval", "qa", "--setup", "vector", "--subset", "dev"]) == 0
    assert seen["setup"] == "vector" and seen["subset"] == "dev" and seen["pin"] is False
    assert cli.main(["eval", "qa", "--pin"]) == 0 and seen["pin"] is True
    with pytest.raises(SystemExit):
        cli.main(["eval", "qa", "--setup", "bogus"])


# --- the live database ---

def real_driver():
    neo4j = pytest.importorskip("neo4j")
    uri, user, password = config.neo4j_settings()
    try:
        driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))
        driver.verify_connectivity()
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        pytest.skip(f"Neo4j is not reachable: {exc}")
    return driver


@pytest.mark.data
@pytest.mark.neo4j
def test_gold_answers_compute_on_the_pinned_build():
    if not qa.GOLD_FILE.exists():
        pytest.skip("benchmark/qa/gold.json isn't written yet (phmsa-kg eval qa --pin)")
    driver = real_driver()
    try:
        pinned = json.loads(qa.GOLD_FILE.read_text())
        held = qa.current_state(driver)
        if held["build"] != pinned["build"]:
            pytest.skip(f"Neo4j holds {held['build']}, not the pinned {pinned['build']}: run make demo-db, then "
                        "phmsa-kg eval qa --pin")
        qa.check_pinned(driver, pinned)
        questions = qa.load_questions()
        assert set(pinned["questions"]) == {q.id for q in questions}
        for q in questions:
            assert qa.compute_gold(driver, q) == pinned["questions"][q.id], q.id
        cq2 = [pinned["questions"][q.id]["value"] for q in questions if q.cq == 2]
        assert sum(cq2) == 5  # half of CQ2 is significant, by the project's rule
    finally:
        driver.close()


@pytest.mark.llm
def test_one_question_per_setup(monkeypatch, tmp_path):
    """One question for each setup, live (under $0.05): the vector baseline, the single agent and the multi-agent
    system answer a CQ1 question over the pinned build, and each answer is scored and logged under `qa`."""
    monkeypatch.delenv("PHMSA_KG_CACHE_DIR")  # the live test spends from the real, shared log
    monkeypatch.setattr(spend, "USAGE_LOG", config.cache_dir() / "llm-usage.jsonl")
    from phmsa_kg.llm import calls

    if not calls.make_client().auth_headers:
        pytest.skip("no Anthropic credentials (set ANTHROPIC_API_KEY in the environment or .env)")
    if not qa.GOLD_FILE.exists():
        pytest.skip("benchmark/qa/gold.json isn't written yet")
    driver = real_driver()
    try:
        questions = [q for q in qa.load_questions() if q.id == "cq1-02"]
        for setup in ("vector", "single", "multi"):
            out = qa.run(setup, questions, driver=driver, gold=json.loads(qa.GOLD_FILE.read_text()),
                         out=tmp_path / f"{setup}.jsonl")
            (line,) = [json.loads(x) for x in out.read_text().splitlines()]
            assert line["cost"] > 0 and line["latency_s"] > 0 and 0 <= line["accuracy"] <= 1
    finally:
        driver.close()


def test_cq3_gold_stops_at_the_date_the_tools_answer_for():
    # cited_sections counts incidents and cases dated up to as_of (AS_OF_LATEST by default); so must CQ3's gold
    from phmsa_kg.analytics.graph import AS_OF_LATEST

    cq3 = [q for q in qa.load_questions() if q.gold.query == "cq3-sections.cypher"]
    assert len(cq3) == 10 and all(q.gold.params.get("as_of") == AS_OF_LATEST.isoformat() for q in cq3)
    for name in ("cq3-sections.cypher", "cq3-sections-all.cypher"):
        text = (qa.QUERIES_DIR / name).read_text()
        assert "i.date <= date($as_of)" in text and "c.opened <= date($as_of)" in text, name
