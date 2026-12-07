"""Test 7's faithfulness judge: one request per claim with its cited evidence and the records behind it, a verdict
that stands only on a quote found in that evidence, and the scores. Everything here is invented and runs on a stand-in
batch: nothing calls the network."""

import json
from types import SimpleNamespace

import pytest
from test_llm import FakeBatches, message

from phmsa_kg import config
from phmsa_kg.agents.brief import AnswerDraft, AnswerResult, BriefDraft, Claim, RankedUnit, Reason, RuleToCheck
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.evaluation import test7
from phmsa_kg.ids import incident_iri, operator_iri
from phmsa_kg.llm import calls

INCIDENT = incident_iri("hl", "20100181")


def ledger():
    return EvidenceLedger.of([
        {"evidence_id": "E1", "tool": "check_significance", "arguments": {"incident": "hl/20100181"},
         "build_id": "b1", "values": {"found": True, "criteria": ["fatality or injury"], "facts": {"fatalities": 2}},
         "sources": [INCIDENT], "retrieved_at": "2026-11-16T00:00:00+00:00"},
        {"evidence_id": "E2", "tool": "rank_operators", "arguments": {"state": "TX"}, "build_id": "b1",
         "values": {"rows": [{"operator": "1", "score": 0.5}]}, "sources": [operator_iri(1)],
         "retrieved_at": "2026-11-16T00:00:00+00:00"}])


def brief():
    return BriefDraft(question="q", caveats=["a caveat cites nothing"], ranking=[RankedUnit(
        rank=1, operator="1", operator_name="ACME", reasons=[Reason(text="The incident had 2 fatalities.",
                                                                     evidence=["E1"])],
        rules_to_check=[RuleToCheck(section="195.452", why="Integrity management applies.", evidence=["E2"])])])


def answer():
    return AnswerDraft(question="q", claims=[Claim(text="Two people died.", evidence=["E1"])],
                       result=AnswerResult(kind="number", items=[], value=2), caveats=[])


def judged():
    return [test7.JudgedBrief("single", "b-1", brief(), ledger()), test7.JudgedBrief("multi", "a-1", answer(), ledger())]


def describe(iri):
    return {"fatalities": 2, "material": "STEEL"} if iri == INCIDENT else None


def test_judge_requests_carry_the_claim_and_its_evidence():
    requests = test7.judge_requests(judged(), describe)
    assert len(requests) == 3  # a reason, a rule and a claim: caveats cite nothing, so they aren't judged
    texts = {}
    for custom_id, params in requests.items():
        assert len(custom_id) <= 64 and all(c.isalnum() or c in "_-" for c in custom_id)
        assert params["model"] == "claude-haiku-5-5"
        assert not {"temperature", "top_p", "top_k"} & set(params)
        assert params["messages"][-1]["role"] == "user"  # no prefill
        assert params["output_config"]["format"]["type"] == "json_schema"
        assert params["system"][0]["cache_control"] == {"type": "ephemeral"}
        texts[custom_id] = params["messages"][0]["content"]
        calls.refuse_forbidden(params)
    reason = next(t for t in texts.values() if "The incident had 2 fatalities." in t)
    assert "fatalities" in reason and "fatality or injury" in reason  # the cited item's values
    assert "material: STEEL" in reason  # the record behind its source, from describe
    assert "rank_operators" not in reason and "score" not in reason  # E2 is not cited by this claim
    rule = next(t for t in texts.values() if "Integrity management applies." in t)
    assert "195.452" in rule and "score" in rule and "material: STEEL" not in rule
    assert len({p["messages"][0]["content"] for p in requests.values()}) == 3
    assert test7.judge_requests(judged(), describe) == requests  # the same on every run


def test_a_ranking_claim_names_the_unit_it_is_about():
    texts = [p["messages"][0]["content"] for p in test7.judge_requests(judged(), describe).values()]
    reason = next(t for t in texts if "The incident had 2 fatalities." in t)
    rule = next(t for t in texts if "Integrity management applies." in t)
    claim = next(t for t in texts if "Two people died." in t)
    for text in (reason, rule):  # a reason or a rule says nothing of its unit, so the judge is told which it is
        assert text.startswith("About: the unit ranked 1 in the brief, operator ID 1 (ACME)\n\nClaim:\n")
    assert claim.startswith("Claim:\n")  # an answer's claims stand on their own
    assert "About:" in test7.load_prompt()  # and the prompt says what the line is for
    assert test7.VERSION == "faithfulness-judge-v2"


def test_a_verdict_without_a_locatable_quote_is_unsupported():
    evidence = "facts.fatalities: 2\ncriteria: fatality or injury [NAME] more"

    def reply(verdict, quote):
        return message(text=json.dumps({"verdict": verdict, "quote": quote}))

    assert test7.verdict_of(reply("supported", "facts.fatalities: 2"), evidence) == "supported"
    assert test7.verdict_of(reply("partly", "FATALITY   or injury"), evidence) == "partly"  # case and spacing
    assert test7.verdict_of(reply("supported", "facts.fatalities: 3"), evidence) == "unsupported"  # not there
    assert test7.verdict_of(reply("supported", "injury [NAME] more"), evidence) == "unsupported"  # across a name
    assert test7.verdict_of(reply("supported", ""), evidence) == "unsupported"
    assert test7.verdict_of(reply("unsupported", "nothing here"), evidence) == "unsupported"
    assert test7.verdict_of(message(text="not json"), evidence) == "unsupported"
    assert test7.verdict_of(json.loads(reply("supported", "facts.fatalities: 2").content[0].text), evidence) == "supported"


def test_faithfulness_and_agreement_scores():
    verdicts = {"a": ("single", "supported"), "b": ("single", "partly"), "c": ("single", "unsupported"),
                "d": ("single", "supported"), "e": ("multi", "supported"), "f": ("multi", "supported")}
    scores = test7.faithfulness(verdicts)
    assert scores["single"].claims == 4 and scores["single"].supported == 2 and scores["single"].share == 0.5
    assert (scores["single"].partly, scores["single"].unsupported) == (1, 1)
    assert scores["multi"].share == 1.0
    judge = {"a": "supported", "b": "partly", "c": "unsupported", "d": "supported"}
    maintainer = {"a": "supported", "b": "unsupported", "c": "unsupported", "d": "partly", "z": "supported"}
    agreement = test7.agreement(judge, maintainer)
    assert agreement.checked == 4 and agreement.same == 2 and agreement.share == 0.5  # z was never judged
    assert agreement.binary == 0.75  # supported against anything less, 3 of 4
    assert -1 <= agreement.kappa <= 1
    perfect = test7.agreement(judge, dict(judge))
    assert perfect.share == 1.0 and perfect.kappa == pytest.approx(1.0)


def test_the_sheet_samples_by_verdict_and_holds_nothing_unjudged(tmp_path):
    claims = {f"c{n}": ("single" if n % 2 else "multi", f"claim {n}") for n in range(60)}
    verdicts = {f"c{n}": ("supported" if n < 40 else "partly" if n < 50 else "unsupported") for n in range(60)}
    rows = test7.sheet_rows(claims, verdicts, size=30)
    assert len(rows) == 30 and len({r["claim"] for r in rows}) == 30
    by = {v: sum(r["judge"] == v for r in rows) for v in ("supported", "partly", "unsupported")}
    assert by == {"supported": 10, "partly": 10, "unsupported": 10}
    assert test7.sheet_rows(claims, verdicts, size=30) == rows
    few = test7.sheet_rows(claims, {k: v for k, v in verdicts.items() if k in {"c0", "c1", "c55"}}, size=30)
    assert {r["claim"] for r in few} == {"c0", "c1", "c55"}  # a stratum with little takes all it has
    path = tmp_path / "sheet.csv"
    assert test7.write_sheet(path, rows) == 30
    with pytest.raises(test7.SheetHasChecks):
        path.write_text(path.read_text().replace(",\n", ",partly\n", 1))
        test7.write_sheet(path, rows)


class Scripted(FakeBatches):
    def __init__(self, texts):
        super().__init__({})
        self.texts = texts

    def results(self, batch_id):
        for custom_id in self.current:
            yield SimpleNamespace(custom_id=custom_id, result=SimpleNamespace(
                type="succeeded", message=message(text=self.texts[custom_id])))


def test_the_judge_runs_in_one_batch_under_its_purpose_on_a_stand_in():
    from phmsa_kg.llm import spend
    from phmsa_kg.llm.cache import ResultCache

    requests = test7.judge_requests(judged(), describe)
    claims = test7.claims_of(judged(), describe)
    texts = {c.custom_id: json.dumps({"verdict": "supported", "quote": c.evidence_text.splitlines()[0]})
             for c in claims}
    first = next(iter(texts))
    texts[first] = json.dumps({"verdict": "supported", "quote": "words that are not there"})
    batch = Scripted(texts)
    client = SimpleNamespace(messages=SimpleNamespace(batches=batch))
    verdicts = test7.judge(client, judged(), describe, cache=ResultCache("judge-test"), poll_seconds=0)
    assert batch.created == 1 and sorted(batch.submitted[0]) == sorted(requests)
    assert verdicts[first][1] == "unsupported" and sum(v == "supported" for _, v in verdicts.values()) == 2
    assert {line["purpose"] for line in map(json.loads, spend.USAGE_LOG.read_text().splitlines())
            if "purpose" in line} == {"judge"}
    assert config.JUDGE_PROMPT == test7.VERSION


@pytest.mark.llm
def test_judge_one_claim(monkeypatch):
    """One invented claim through the live Haiku 5.5, unbatched: the reply fits the schema and its quote is in the
    evidence. Under $0.001. Skipped without credentials."""
    from phmsa_kg import config as cfg
    from phmsa_kg.llm import spend
    from phmsa_kg.llm.trace import Trace, new_run_id

    client = calls.make_client()
    if not client.auth_headers:
        pytest.skip("no Anthropic credentials (set ANTHROPIC_API_KEY in the environment or .env)")
    monkeypatch.delenv("PHMSA_KG_CACHE_DIR")
    monkeypatch.setattr(spend, "USAGE_LOG", cfg.cache_dir() / "llm-usage.jsonl")
    (claim,) = [c for c in test7.claims_of(judged(), describe) if "2 fatalities" in c.text]
    params = test7.judge_requests(judged(), describe)[claim.custom_id]
    got = calls.create_validated(client, test7.Verdict, purpose="smoke", role="judge",
                                 trace=Trace(new_run_id(), "smoke", build_id="live"), prompt_version=test7.VERSION,
                                 **params)
    assert test7.verdict_of(got, claim.evidence_text) in ("supported", "partly", "unsupported")


def test_the_sheet_shows_the_label_and_the_cited_evidence():
    claims = {"c0": ("single", "claim 0", "b1 rank 1 reason 0", "[e1] tool: find_operator\nvalues: x")}
    rows = test7.sheet_rows(claims, {"c0": "supported"}, size=3)
    assert rows[0]["label"] == "b1 rank 1 reason 0" and rows[0]["evidence_text"].startswith("[e1] tool")
    assert {"label", "evidence_text"} <= set(test7.SHEET_COLUMNS)
    assert test7.SHEET_COLUMNS[-1] == "maintainer"


def test_the_report_says_the_spot_check_is_not_a_population_estimate():
    agreement = test7.Agreement(3, 2, 2, 0.5)
    assert "stratified" in test7.render({}, agreement).lower()


def test_a_saved_brief_is_added_to_the_judge_file_as_test7_reads_it(tmp_path):
    # phmsa-kg brief --judge keeps each brief, its setup and its ledger in the file eval test7 judges
    from phmsa_kg import cli
    from phmsa_kg.agents.brief import Brief

    path = tmp_path / "briefs.json"
    final = Brief(**brief().model_dump(), as_of="2026-08-31", build_id="b-test", removed_claims=["a stripped claim"])
    items = [item.model_dump() for item in ledger().items]
    assert test7.save_judged(path, test7.judged_entry("single", "20261201T000000Z-single", final, items)) == 1
    assert test7.save_judged(path, test7.judged_entry("single", "20261201T000000Z-single", final, items)) == 1
    assert test7.save_judged(path, test7.judged_entry("multi", "20261201T000100Z-multi", final, items)) == 2
    first = cli._judged_briefs(path)[0]
    assert first.setup == "single" and first.brief_id == "20261201T000000Z-single" and first.draft == brief()
    assert len(first.ledger.items) == len(items)
