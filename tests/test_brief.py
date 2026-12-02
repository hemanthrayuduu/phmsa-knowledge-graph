import asyncio
import json
from types import SimpleNamespace

import pytest
from anthropic.lib.tools import ToolError
from test_mcp_client import RANKED, ROWS, in_memory

from phmsa_kg.agents import mcp_client, single
from phmsa_kg.agents.brief import (
    AnswerDraft,
    AnswerResult,
    BriefDraft,
    Claim,
    RankedUnit,
    Reason,
    RuleToCheck,
    check_answer,
    check_citations,
    check_claims,
    check_saved,
    strip_answer,
    strip_failing,
)
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.ids import incident_iri, operator_iri
from phmsa_kg.llm import spend
from phmsa_kg.llm.trace import Trace
from phmsa_kg.mcp_server.evidence import evidence
from phmsa_kg.mcp_server.graph_tools import BUILD

SOURCE = "https://hemanthrayuduu.github.io/phmsa-knowledge-graph/id/cfr/49/195.573"
RANK_TX = {"state": "TX", "system": "hl", "k": 5}


def add(ledger: EvidenceLedger, tool: str, arguments: dict, values: dict, sources: list[str]):
    return ledger.record(evidence(tool, arguments, values, sources, ledger.build_id))


def ledger_with_e1() -> EvidenceLedger:
    """E1 is an operator's profile, E2 the ranking whose top two units are operator 1 (A CO) and operator 2 (B CO)."""
    ledger = EvidenceLedger("test-build")
    add(ledger, "operator_profile", {"operator_id": 1}, {"sig_rate": 2.4137, "incidents": 31}, [SOURCE])
    units = [{"rank": rank, "operator_id": rank, "operator": f"{name} CO", "operator_iri": operator_iri(rank),
              "score": 9.0 - rank} for rank, name in ((1, "A"), (2, "B"))]
    add(ledger, "rank_operators", {"state": "TX", "system": "hl", "k": 2},
        {"state": "TX", "system": "hl", "as_of": "2026-08-31", "units": units}, [operator_iri(1)])
    return ledger


def unit(reasons: list[Reason] | None = None, rules: list[RuleToCheck] | None = None, rank: int = 1,
         operator: str = "1", name: str = "A CO") -> RankedUnit:
    return RankedUnit(rank=rank, operator=operator, operator_name=name, reasons=reasons or [],
                      rules_to_check=rules or [])


def draft(reasons: list[Reason], rules: list[RuleToCheck] | None = None) -> BriefDraft:
    return BriefDraft(question="Which units first?", ranking=[unit(reasons, rules)], caveats=[])


def run(coroutine):
    return asyncio.run(coroutine)


def test_check_citations():
    brief = draft(
        [Reason(text="2.41 significant incidents per 1,000 mile-years", evidence=["E1"]),
         Reason(text="2.5 significant incidents per 1,000 mile-years", evidence=["E1"]),
         Reason(text="31 incidents", evidence=["E9"]),
         Reason(text="31 incidents", evidence=[]),
         Reason(text="The operator runs 193.7 miles of pipe", evidence=["E1"]),
         Reason(text="Alleged violation of 195.404 in 31 cases", evidence=["E1"]),
         Reason(text="Alleged violation of 195.573 in 31 cases", evidence=["E1"]),
         Reason(text="Alleged violation of 49 CFR 195.573(b)(1) in 31 cases", evidence=["E1"])],
        [RuleToCheck(section="195.452", why="alleged in past cases", evidence=["E1"]),
         RuleToCheck(section="195.573", why="alleged in past cases", evidence=["E1"])])
    failures = check_citations(brief, ledger_with_e1())
    assert len(failures) == 6
    assert "rank 1 reason 2" in failures[0] and "2.5" in failures[0]
    assert "rank 1 reason 3" in failures[1] and "E9" in failures[1]
    assert "rank 1 reason 4" in failures[2]
    assert "rank 1 reason 5" in failures[3] and "193.7" in failures[3]  # a section-looking figure stays a figure
    assert "rank 1 reason 6" in failures[4] and "195.404" in failures[4]  # a section the evidence doesn't name
    assert "rank 1 rule 1" in failures[5] and "195.452" in failures[5]


def test_a_long_decimal_claim_against_a_large_value_is_no_match_not_a_crash():
    ledger = EvidenceLedger("test-build")
    add(ledger, "operator_profile", {"operator_id": 1}, {"miles": 10**30, "incidents": 31}, [SOURCE])
    add(ledger, "rank_operators", {}, {"units": [{"rank": 1, "operator_id": 1, "operator": "A CO"}]}, [])
    brief = draft([Reason(text="It runs 1.123456789 miles", evidence=["E1"]),  # 10**30 can't carry 9 decimal places
                   Reason(text="It has 31 incidents", evidence=["E1"])])
    failures = check_citations(brief, ledger)
    assert len(failures) == 1 and "rank 1 reason 1" in failures[0] and "1.123456789" in failures[0]


def test_a_unit_must_match_the_ranking_in_the_ledger():
    ledger = ledger_with_e1()
    right_by_iri = unit(operator=operator_iri(2), rank=2, name="b  co")  # the IRI works, and so does a recased name
    invented = unit(operator="999", name="NEVER RANKED INC")
    wrong_rank = unit(operator="1", name="A CO", rank=2)
    wrong_name = unit(operator="1", name="Z CO")
    for wrong, why in ((invented, "999"), (wrong_rank, "at rank 1, not 2"), (wrong_name, "Z CO")):
        failures = check_citations(BriefDraft(question="q", ranking=[wrong], caveats=[]), ledger)
        assert len(failures) == 1 and failures[0].startswith(f"rank {wrong.rank} unit ") and why in failures[0]
    assert check_citations(BriefDraft(question="q", ranking=[unit(), right_by_iri], caveats=[]), ledger) == []


def test_a_unit_without_any_ranking_in_the_ledger_fails():
    ledger = EvidenceLedger("test-build")
    add(ledger, "operator_profile", {"operator_id": 1}, {"incidents": 31}, [SOURCE])
    failures = check_citations(BriefDraft(question="q", ranking=[unit()], caveats=[]), ledger)
    assert len(failures) == 1 and "rank_operators" in failures[0]


def test_ranks_must_be_unique():
    twice = BriefDraft(question="q", ranking=[unit(), unit()], caveats=[])  # both match the ledger's first unit
    failures = check_citations(twice, ledger_with_e1())
    assert len(failures) == 2 and all(line.startswith("rank 1 unit ") and "used by 2 units" in line
                                      for line in failures)


def test_strip_failing_removes_a_unit_whose_header_fails():
    ledger = ledger_with_e1()
    good = Reason(text="2.41 significant incidents", evidence=["E1"])
    brief = BriefDraft(question="q", caveats=[], ranking=[
        unit([good]), unit([good], rank=2, operator="999", name="NEVER RANKED INC")])
    failures = check_citations(brief, ledger)
    stripped = strip_failing(brief, failures, as_of="2026-08-31", build_id="test-build")
    assert [(u.rank, u.operator) for u in stripped.ranking] == [(1, "1")]
    assert len(stripped.removed_claims) == 1 and "NEVER RANKED INC" in stripped.removed_claims[0]


def test_strip_failing_moves_claims():
    ledger = ledger_with_e1()
    brief = draft([Reason(text="2.41 significant incidents", evidence=["E1"]),
                   Reason(text="2.5 significant incidents", evidence=["E1"])])
    failures = check_citations(brief, ledger)
    stripped = strip_failing(brief, failures, as_of="2026-08-31", build_id="test-build")
    assert [reason.text for reason in stripped.ranking[0].reasons] == ["2.41 significant incidents"]
    assert len(stripped.removed_claims) == 1 and "2.5 significant incidents" in stripped.removed_claims[0]
    assert (stripped.as_of, stripped.build_id) == ("2026-08-31", "test-build")


def test_a_claim_of_a_violation_without_alleged_fails():
    ledger = EvidenceLedger("test-build")
    cited = add(ledger, "enforcement_history", {"operator_id": 1},
                {"most_cited_sections": [{"number": "195.452", "citations": 3}]}, [SOURCE]).evidence_id
    order = add(ledger, "cited_sections", {"cause_category": "CORROSION FAILURE"},
                {"sections": [{"number": "195.452", "outcome": "upheld"}]},
                [SOURCE]).evidence_id
    claims = [Claim(text="The operator violated 195.452 in 3 cases", evidence=[cited]),
              Claim(text="Its 3 violations of 195.452 are the most cited", evidence=[cited]),
              Claim(text="It allegedly violated 195.452 in 3 cases", evidence=[cited]),
              Claim(text="195.452 is the section most cited as an alleged violation, 3 times", evidence=[cited]),
              Claim(text="Its cases fall in 3 violation categories", evidence=[cited]),
              Claim(text="The final order upheld the violation of 195.452", evidence=[order]),
              Claim(text="The final order upheld the violation of 195.452", evidence=[cited])]
    failures = check_claims(claims, ledger)
    assert [line.split(' "')[0] for line in failures] == ["claim 1", "claim 2", "claim 7"]
    assert all("alleged" in line for line in failures)
    ledger_with_ranking = ledger_with_e1()
    add(ledger_with_ranking, "enforcement_history", {"operator_id": 1},
        {"most_cited_sections": [{"number": "195.452", "citations": 3}]}, [SOURCE])
    brief = draft([Reason(text="The operator VIOLATED 195.452 three times", evidence=["E3"])],
                  [RuleToCheck(section="195.452", why="the operator violated it", evidence=["E3"])])
    assert [line.split(' "')[0] for line in check_citations(brief, ledger_with_ranking)] == ["rank 1 reason 1",
                                                                                            "rank 1 rule 1"]


def test_a_final_order_excuses_a_claim_only_when_its_outcome_matches():
    ledger = EvidenceLedger("test-build")

    def held(*outcomes):
        rows = [{"number": "195.452", "outcome": outcome} for outcome in outcomes]
        return add(ledger, "cited_sections", {"cause_category": "CORROSION FAILURE"}, {"sections": rows},
                   [SOURCE]).evidence_id

    upheld, withdrawn, undecided, blank, both = (held("upheld"), held("withdrawn"), held("not decided"), held(""),
                                                 held("upheld", "withdrawn"))
    cases = [  # (the claim, the evidence it cites, whether it passes)
        ("The final order upheld the violation of 195.452", upheld, True),
        ("The final order found a violation of 195.452", upheld, True),
        ("The final order upheld the violation of 195.452", withdrawn, False),
        ("The final order found a violation of 195.452", withdrawn, False),
        ("The final order withdrawn the violation of 195.452", withdrawn, True),
        ("The final order dismissed the violation of 195.452", withdrawn, True),
        ("The final order dismissed the violation of 195.452", upheld, False),
        ("The final order withdrew the violation of 195.452, which it dismissed", withdrawn, True),
        ("The final order upheld the violation of 195.452", undecided, False),
        ("The final order upheld the violation of 195.452", blank, False),
        ("The final order upheld the violation of 195.452 and withdrew another violation of 195.452", upheld, False),
        ("The final order upheld the violation of 195.452 and withdrew another violation of 195.452", both, True),
        ("The final order upheld one violation and withdrawn another violation", both, False),  # names no record
        ("The final order reduced the violation of 195.452", upheld, False),  # neither word: no pairing to match
        ("The final order upheld the violation of 195.452", both, True),
        ("The operator violated 195.452", upheld, False)]  # not about a final order at all
    failures = check_claims([Claim(text=text, evidence=[evidence]) for text, evidence, _ in cases], ledger)
    failed = {int(line.split(" ")[1]) - 1 for line in failures}
    assert failed == {i for i, (_, _, passes) in enumerate(cases) if not passes}


def test_a_final_order_claim_is_excused_only_by_the_record_it_names():
    ledger = EvidenceLedger("test-build")
    rows = [{"number": "195.452", "order_outcomes": [{"outcome": "upheld", "violations": 1, "sources": ["o/1"]}]},
            {"number": "195.402", "order_outcomes": [{"outcome": "withdrawn", "violations": 1, "sources": ["o/2"]}]}]
    one = add(ledger, "cited_sections", {"cause_category": "CORROSION FAILURE"}, {"sections": rows},
              [SOURCE]).evidence_id
    cases = [("The final order withdrew the 195.402 violation", True),
             ("The final order withdrew the 195.452 violation", False),
             ("The final order upheld the 195.452 violation", True),
             ("The final order withdrew the violation", False),
             ("The final order upheld 195.452 and withdrew 195.402, both violations", False)]
    failures = check_claims([Claim(text=text, evidence=[one]) for text, _ in cases], ledger)
    assert {int(line.split(" ")[1]) - 1 for line in failures} == {i for i, (_, ok) in enumerate(cases) if not ok}


def test_a_violation_record_is_named_by_its_citation_or_iri():
    ledger = EvidenceLedger("test-build")
    rows = [{"violation": "id/case/alpha/violation/first", "citation": "195.452(h)", "outcome": "upheld"},
            {"violation": "id/case/alpha/violation/second", "citation": "195.402(a)", "outcome": "withdrawn"}]
    one = add(ledger, "cited_sections", {"cause_category": "X"}, {"decided": rows}, [SOURCE]).evidence_id
    cases = [("The final order upheld the violation id/case/alpha/violation/first", True),
             ("The final order withdrew the violation id/case/alpha/violation/first", False),
             ("The final order withdrew the violation of 195.402(a)", True)]
    failures = check_claims([Claim(text=text, evidence=[one]) for text, _ in cases], ledger)
    assert {int(line.split(" ")[1]) - 1 for line in failures} == {i for i, (_, ok) in enumerate(cases) if not ok}


def test_outcome_words_are_read_with_negation_inflections_and_a_narrow_found():
    ledger = EvidenceLedger("test-build")
    upheld = add(ledger, "cited_sections", {"c": "1"}, {"sections": [{"number": "195.452", "outcome": "upheld"}]},
                 [SOURCE]).evidence_id
    withdrawn = add(ledger, "cited_sections", {"c": "2"}, {"sections": [{"number": "195.452", "outcome": "withdrawn"}]},
                    [SOURCE]).evidence_id
    cases = [("The final order was not upheld as a violation of 195.452", upheld, False),
             ("The final order did not uphold the violation of 195.452", upheld, False),
             ("The final order never upheld the violation of 195.452", upheld, False),
             ("The final order didn't dismiss the violation of 195.452", withdrawn, False),
             ("The final order did not find a violation of 195.452", upheld, False),
             ("The final order upholds the violation of 195.452", upheld, True),
             ("The final order is upholding the violation of 195.452", upheld, True),
             ("The final order withdrew the violation of 195.452", withdrawn, True),
             ("The final order withdraws the violation of 195.452", withdrawn, True),
             ("The final order is withdrawing the violation of 195.452", withdrawn, True),
             ("The final order dismisses the violation of 195.452", withdrawn, True),
             ("The final order is dismissing the violation of 195.452", withdrawn, True),
             ("The final order found a violation of 195.452", upheld, True),
             ("The final order found violations of 195.452", upheld, True),
             ("The final order found the operator violated 195.452", upheld, False),
             ("The final order found the operator slow on 195.452, a violation", upheld, False)]
    failures = check_claims([Claim(text=text, evidence=[ev]) for text, ev, _ in cases], ledger)
    assert {int(line.split(" ")[1]) - 1 for line in failures} == {i for i, (*_, ok) in enumerate(cases) if not ok}


def test_no_todo_is_left_for_the_final_order_exception():
    import inspect

    from phmsa_kg.agents import brief

    assert "TODO(Task 12)" not in inspect.getsource(brief)


def labels(failures: list[str]) -> list[str]:
    return [line.split(' "')[0] for line in failures]


def test_a_number_is_matched_only_against_the_numbers_of_the_items_a_claim_cites():
    ledger = EvidenceLedger("test-build")
    dated = add(ledger, "operator_profile", {"operator_id": 3},
                {"latest": [{"iri": incident_iri("hl", "20190003"), "date": "2019-03-04",
                             "operator_iri": operator_iri(3)}], "note": "3 made-up words"},
                [operator_iri(3)]).evidence_id
    counted = add(ledger, "incident_counts", {"field": "cause"},
                  {"counts": [{"value": "CORROSION FAILURE", "count": 12, "share": 0.35812, "miles": "1,234.5"}]},
                  []).evidence_id
    claims = [Claim(text="3 incidents", evidence=[dated]),  # its only 3 is in a date, an IRI and a sentence
              Claim(text="12 incidents", evidence=[counted]),
              Claim(text="12 incidents", evidence=[dated]),  # the 12 is in an item the claim doesn't cite
              Claim(text="A share of 0.358", evidence=[counted]),  # at the claim's own precision
              Claim(text="A share of 36%", evidence=[counted]),  # a percent sign reads the share as a percent
              Claim(text="A share of 36", evidence=[counted]),  # without one, 36 is not 0.35812
              Claim(text="1,234.5 miles", evidence=[counted]),  # a string that is a number and nothing else is one
              Claim(text="Its latest incident was on 2019-03-04", evidence=[dated]),  # a date the item holds
              Claim(text="Its latest incident was on 2019-03-05", evidence=[dated])]
    assert labels(check_claims(claims, ledger)) == ["claim 1", "claim 3", "claim 6", "claim 9"]

    def answer(result: AnswerResult) -> AnswerDraft:
        return AnswerDraft(question="q", claims=[Claim(text="Its latest incident was on 2019-03-04", evidence=[dated])],
                           result=result, caveats=[])

    for wrong in (AnswerResult(kind="number", items=[], value=3), AnswerResult(kind="list", items=["3"], value=None)):
        assert labels(check_answer(answer(wrong), ledger)) == ["result"]  # a result's number too


def test_a_label_the_evidence_holds_and_an_evidence_id_are_not_figures():
    # these false failures emptied true answers at random: "the pre-1940 decade row" read as the number 1940, and
    # "(E1)" as the number 1
    ledger = EvidenceLedger("test-build")
    rates = add(ledger, "incident_rates", {"system": "hl", "dimension": "decade"},
                {"rows": [{"decade": "pre-1940", "incidents": 57, "rate": 0.46702},
                          {"decade": "1940s", "incidents": 111, "rate": 0.45547}],
                 "note": "3 made-up words"}, []).evidence_id
    claims = [Claim(text="The pre-1940 decade row shows 57 incidents", evidence=[rates]),
              Claim(text="The 1940s rate is 0.455 per 1,000 mile-years (E1)", evidence=[rates]),
              Claim(text="The PRE-1940 rate rounds to 0.467, as E1 states", evidence=[rates]),
              Claim(text="The 1950s rate is 0.455", evidence=[rates]),  # a decade the evidence doesn't hold
              Claim(text="The 1940s row shows 58 incidents", evidence=[rates]),  # a label doesn't excuse a figure
              Claim(text="3 incidents", evidence=[rates])]  # a digit inside a sentence is still no figure
    assert labels(check_claims(claims, ledger)) == ["claim 4", "claim 5", "claim 6"]


def test_alleged_must_sit_beside_the_violation_word():
    ledger = EvidenceLedger("test-build")
    cited = add(ledger, "enforcement_history", {"operator_id": 1},
                {"most_cited_sections": [{"number": "195.452", "citations": 3}]}, [SOURCE]).evidence_id
    failing = ["Operator X violated 195.452 (the case is alleged elsewhere)",  # the review's example
               "Operator X violated 195.452; the case is alleged",
               "Operator X violated 195.452 — the case is alleged",
               "There were no violations of 195.452",
               "An alleged violation in one case and a violation of 195.452 in three more",
               "Operator X breached 195.452", "A breach of 195.452", "Its non-compliance with 195.452",
               "It was noncompliant with 195.452", "It was non-compliant with 195.452", "It contravened 195.452",
               "A contravention of 195.452", "An infraction of 195.452", "It failed to comply with 195.452",
               "It fails to comply with 195.452"]
    passing = ["An alleged violation of 195.452", "It allegedly breached 195.452", "195.452 was violated, as alleged",
               "Its alleged non-compliance with 195.452", "It allegedly failed to comply with 195.452",
               "An alleged (and later settled) violation of 195.452", "Its cases fall in 3 violation categories"]
    failures = check_claims([Claim(text=text, evidence=[cited]) for text in failing + passing], ledger)
    assert labels(failures) == [f"claim {number}" for number in range(1, len(failing) + 1)]
    assert all("alleged" in line for line in failures)


def test_caveats_are_checked_and_a_failing_one_is_removed():
    ledger = ledger_with_e1()  # E1: incidents 31; E2: the ranking, as of 2026-08-31
    caveats = ["Rates are per 1,000 mile-years, as of 2026-08-31", "The operator violated 195.452",
               "Only 99 incidents name a manufacturer", "The operator had 31 incidents"]
    brief = BriefDraft(question="q", ranking=[unit()], caveats=caveats)
    failures = check_citations(brief, ledger)
    assert labels(failures) == ["caveat 2", "caveat 3"]
    stripped = strip_failing(brief, failures, as_of="2026-08-31", build_id="test-build")
    assert stripped.caveats == [caveats[0], caveats[3]] and stripped.removed_claims == failures
    answer = AnswerDraft(question="q", claims=[], result=AnswerResult(kind="list", items=[], value=None),
                         caveats=["Operator 1 breached 195.452", "31 incidents in all"])
    lines = check_answer(answer, ledger)
    assert labels(lines) == ["caveat 1"]
    stripped_answer = strip_answer(answer, lines, as_of="2026-08-31", build_id="test-build")
    assert stripped_answer.caveats == ["31 incidents in all"] and stripped_answer.removed_claims == lines


def test_a_yes_no_or_number_result_must_be_given_and_backed():
    ledger = EvidenceLedger("test-build")
    e1 = add(ledger, "incident_counts", {"field": "cause"},
             {"counts": [{"value": "CORROSION FAILURE", "incidents": 31}], "latest": "2019-03-04"}, [SOURCE]).evidence_id

    def answer(result: AnswerResult, text: str) -> AnswerDraft:
        return AnswerDraft(question="q", claims=[Claim(text=text, evidence=[e1])], result=result, caveats=[])

    yes, no = AnswerResult(kind="yes_no", items=[], value=True), AnswerResult(kind="yes_no", items=[], value=False)
    says_yes, says_no = "Corrosion is the cause of 31 incidents", "Corrosion is not the cause of 31 incidents"
    assert check_answer(answer(yes, says_yes), ledger) == []
    assert check_answer(answer(no, says_no), ledger) == []
    assert check_answer(answer(AnswerResult(kind="list", items=[], value=None), says_yes), ledger) == []
    wrong = [answer(no, says_yes), answer(yes, says_no),  # no passing claim states that answer
             answer(AnswerResult(kind="yes_no", items=[], value=None), says_yes),  # empty
             answer(AnswerResult(kind="number", items=[], value=None), says_yes),  # empty
             answer(AnswerResult(kind="number", items=[], value=3), "The latest was on 2019-03-04")]  # only in a date
    for draft_answer in wrong:
        lines = check_answer(draft_answer, ledger)
        assert labels(lines) == ["result"], draft_answer.result
        stripped = strip_answer(draft_answer, lines, as_of="2026-08-31", build_id="test-build")
        assert stripped.result.value is None and stripped.removed_claims == lines
        assert check_saved(stripped.model_dump(), ledger) == []  # an emptied result says nothing, so it can be saved


def test_an_answer_result_must_be_in_the_evidence_its_claims_cite():
    ledger = EvidenceLedger("test-build")
    e1 = add(ledger, "incident_counts", {"field": "cause"},
             {"counts": [{"value": "CORROSION FAILURE", "incidents": 31, "share": 0.25}]}, [SOURCE]).evidence_id
    e2 = add(ledger, "find_operator", {"name": "b"}, {"candidates": [{"name": "B CO", "operator_id": 2}]}, []).evidence_id

    def answer(result: AnswerResult, cites: str = e1) -> AnswerDraft:
        return AnswerDraft(question="q", claims=[Claim(text="31 incidents had that cause", evidence=[cites])],
                           result=result, caveats=[])

    assert check_answer(answer(AnswerResult(kind="number", items=[], value=31)), ledger) == []
    assert check_answer(answer(AnswerResult(kind="list", items=["corrosion  failure"], value=None)), ledger) == []
    assert check_answer(answer(AnswerResult(kind="yes_no", items=[], value=True)), ledger) == []
    for wrong in (AnswerResult(kind="number", items=[], value=32), AnswerResult(kind="list", items=["B CO"], value=None)):
        (line,) = check_answer(answer(wrong), ledger)  # B CO is in the ledger, but in nothing a claim cites
        assert line.startswith("result ")
    failing_claim = AnswerDraft(question="q", claims=[Claim(text="32 incidents", evidence=[e1]),
                                                      Claim(text="B CO is the match", evidence=[e2])],
                                result=AnswerResult(kind="number", items=[], value=31), caveats=[])
    lines = check_answer(failing_claim, ledger)  # a failing claim's evidence backs no result
    assert [line.split(' "')[0] for line in lines] == ["claim 1", "result"]


def test_budget_guard(tmp_path, monkeypatch):
    log = tmp_path / "llm-usage.jsonl"
    log.write_text("\n".join(json.dumps({"cost": cost}) for cost in (10.0, 15.01)) + "\n")
    monkeypatch.setattr(spend, "USAGE_LOG", log)

    def refuse(*args, **kwargs):
        raise AssertionError("no client or server may be opened once the budget is spent")

    monkeypatch.setattr(single.anthropic, "AsyncAnthropic", refuse)
    monkeypatch.setattr(single, "open_tools", refuse)
    with pytest.raises(spend.BudgetExceeded):
        run(single.run_brief("Which units first?", "TX", "hl"))
    with pytest.raises(spend.BudgetExceeded):
        run(single.answer("Which operators had the most incidents?"))


class FakeRunner:
    """Stands in for the async tool runner: a turn for each tool use, whose tool it then calls as the runner does
    (what comes back is what the model would see), and a last turn with the notes."""

    def __init__(self, tools, uses, seen, notes):
        self.tools = {tool.name: tool for tool in tools}
        self.uses, self.seen, self.notes = uses, seen, notes

    def __aiter__(self):
        return self.turns()

    async def turns(self):
        usage = SimpleNamespace(input_tokens=1000, output_tokens=200)
        for name, arguments in self.uses:
            yield SimpleNamespace(usage=usage, stop_reason="tool_use",
                                  content=[SimpleNamespace(type="tool_use", name=name, input=arguments)])
            try:
                (block,) = await self.tools[name].call(arguments)
            except ToolError as error:  # an error result: what the model reads is still the ledger's item
                (block,) = error.content
            self.seen.append(json.loads(block["text"]))
        yield SimpleNamespace(usage=usage, stop_reason="end_turn",
                              content=[SimpleNamespace(type="text", text=self.notes)])


class FakeClient:
    """Stands in for anthropic.AsyncAnthropic: the tool loop calls the tools in `uses`, then the writer's replies come
    in turn. A reply is the writer's stop_reason and its text, which is a draft as JSON when all goes well."""

    def __init__(self, replies: list[tuple[str, str]], uses=(), notes: str = "Notes on unit 1."):
        self.replies = iter(replies)
        self.uses, self.notes = list(uses), notes
        self.create_calls: list[dict] = []
        self.runner_calls: list[dict] = []
        self.seen: list[dict] = []  # every tool result the model was handed
        self.beta = SimpleNamespace(messages=SimpleNamespace(tool_runner=self.tool_runner))
        self.messages = SimpleNamespace(create=self.create)

    def tool_runner(self, **kwargs):  # synchronous, as the SDK's is: it returns the runner
        self.runner_calls.append(kwargs)
        return FakeRunner(kwargs["tools"], self.uses, self.seen, self.notes)

    async def create(self, **kwargs):
        self.create_calls.append(kwargs)
        stop_reason, text = next(self.replies)
        usage = SimpleNamespace(input_tokens=2000, output_tokens=500)
        return SimpleNamespace(usage=usage, stop_reason=stop_reason,
                               content=[SimpleNamespace(type="text", text=text)])


def drafted(model) -> tuple[str, str]:
    return "end_turn", model.model_dump_json()


def over_mcp(work, rows=None):
    """Run `work(box)` with the domain server over a stand-in driver, in memory."""
    async def go():
        async with mcp_client.open_tools(in_memory(rows)) as box:
            return await work(box)
    return run(go())


def ranked_unit(reasons: list[Reason]) -> BriefDraft:
    return BriefDraft(question="Which units first?", caveats=[], ranking=[
        RankedUnit(rank=1, operator=str(RANKED["operator_id"]), operator_name=RANKED["operator"], reasons=reasons,
                   rules_to_check=[])])


@pytest.mark.parametrize("reply", [("max_tokens", '{"question": "Which units first?", "ranking": [{"rank": 1'),
                                   ("refusal", "I can't help with that."),
                                   ("end_turn", '{"question": "Which units first?"}')])
def test_a_writer_reply_that_fails_is_still_logged(tmp_path, monkeypatch, reply):
    log = tmp_path / "llm-usage.jsonl"
    monkeypatch.setattr(spend, "USAGE_LOG", log)
    with pytest.raises(single.AgentFailed):
        run(single.write_brief("Which units first?", ledger_with_e1(), "notes", FakeClient([reply])))
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert [entry["purpose"] for entry in entries] == ["investigation"]  # the guard sees what the failed call cost
    assert entries[0]["cost"] == pytest.approx(2000 * 0.10 / 1e6 + 500 * 0.50 / 1e6)


def test_writer_runs_at_high_effort():
    good = ranked_unit([Reason(text="A score of 9.5", evidence=["E1"])])
    client = FakeClient([drafted(good)], uses=[("rank_operators", RANK_TX)])

    brief = over_mcp(lambda box: single.run_brief("Which units first?", "TX", "hl", client=client, tools=box,
                                                  save=False))

    (writer,) = client.create_calls
    assert writer["model"] == "claude-haiku-5-5" and writer["output_config"]["effort"] == "high"
    assert writer["output_config"]["format"]["type"] == "json_schema"
    # room for a large state's brief and its thinking, and still within what the SDK sends without streaming
    assert writer["max_tokens"] == single.WRITER_MAX_TOKENS and 16_000 < single.WRITER_MAX_TOKENS <= 21_333
    (investigator,) = client.runner_calls
    assert investigator["model"] == "claude-haiku-5-5" and investigator["output_config"] == {"effort": "medium"}
    for call in (writer, investigator):
        assert not {"temperature", "top_p", "top_k", "tool_choice", "thinking"} & set(call)
        assert call["messages"][-1]["role"] == "user"  # no prefill
    assert [reason.text for reason in brief.ranking[0].reasons] == ["A score of 9.5"]


def test_run_brief_retries_once_then_strips(tmp_path, monkeypatch):
    log = tmp_path / "llm-usage.jsonl"
    monkeypatch.setattr(spend, "USAGE_LOG", log)
    good = Reason(text="2.41 significant incidents per 1,000 mile-years", evidence=["E1"])
    first = ranked_unit([good, Reason(text="2.5 significant incidents", evidence=["E1"])])
    second = ranked_unit([good, Reason(text="3.7 significant incidents", evidence=["E1"])])
    client = FakeClient([drafted(first), drafted(second)], uses=[("rank_operators", RANK_TX)])
    ledger = EvidenceLedger()

    brief = over_mcp(lambda box: single.run_brief("Which units first?", "TX", "hl", client=client, tools=box,
                                                  ledger=ledger, save=False))

    assert client.seen == [item.model_dump() for item in ledger.items]  # the model saw the ledger and nothing else
    assert [item.tool for item in ledger.items] == ["rank_operators"]  # the check for a ranking is no evidence
    assert len(client.create_calls) == 2
    assert client.create_calls[0]["output_config"]["format"]["type"] == "json_schema"
    retry = json.dumps(client.create_calls[1]["messages"])
    assert "rank 1 reason 2" in retry and "2.5 significant incidents" in retry
    assert "rank 1 reason" not in json.dumps(client.create_calls[0]["messages"])
    assert [tool.name for tool in client.runner_calls[0]["tools"]] == [
        "rank_operators", "operator_profile", "enforcement_history", "cited_sections", "section_text",
        "operator_community", "similar_operators"]
    assert [reason.text for reason in brief.ranking[0].reasons] == [good.text]
    assert len(brief.removed_claims) == 1 and "3.7 significant incidents" in brief.removed_claims[0]
    assert (brief.build_id, brief.as_of, brief.investigation) == ("b-test", "2026-08-31", None)
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(entries) == 4  # the investigator's two turns and the two drafts
    assert entries[0]["cost"] == pytest.approx(1000 * 0.10 / 1e6 + 200 * 0.50 / 1e6)


def test_no_brief_is_written_on_an_empty_ranking(tmp_path, monkeypatch):
    monkeypatch.setattr(spend, "USAGE_LOG", tmp_path / "llm-usage.jsonl")
    monkeypatch.setattr(single, "make_async_client", lambda: pytest.fail("no client may be made without a ranking"))
    client = FakeClient([])
    unranked = {BUILD: ROWS[BUILD]}

    message = r"No saved ranking for TX hl: run phmsa-kg backtest, then phmsa-kg rank --state TX --system hl --save"
    with pytest.raises(single.AgentFailed, match=message):
        over_mcp(lambda box: single.run_brief("Which units first?", "tx", "HL", client=None, tools=box), unranked)
    with pytest.raises(single.AgentFailed):
        over_mcp(lambda box: single.run_brief("Which units first?", "TX", "hl", client=client, tools=box), unranked)

    assert client.runner_calls == [] and client.create_calls == []
    assert not (tmp_path / "llm-usage.jsonl").exists()  # nothing was spent


def test_answer_returns_a_checked_structured_result(tmp_path, monkeypatch):
    monkeypatch.setattr(spend, "USAGE_LOG", tmp_path / "llm-usage.jsonl")
    good = Claim(text="A CO ranks first in TX hazardous liquid with a score of 9.5", evidence=["E1"])
    first = AnswerDraft(question="Which unit ranks first?", claims=[good, Claim(text="It had 4 incidents", evidence=["E1"])],
                        result=AnswerResult(kind="ranking", items=["A CO"], value=None), caveats=["Scores are saved."])
    second = first.model_copy(update={"claims": [good, Claim(text="It had 5 incidents", evidence=["E1"])]})
    client = FakeClient([drafted(first), drafted(second)], uses=[("rank_operators", RANK_TX)],
                        notes="A CO ranks first.")
    ledger = EvidenceLedger()

    answer = over_mcp(lambda box: single.answer("Which unit ranks first?", client=client, tools=box, ledger=ledger,
                                                save=False))

    assert client.seen == [item.model_dump() for item in ledger.items]
    assert answer.claims == [good] and answer.result == AnswerResult(kind="ranking", items=["A CO"], value=None)
    assert len(answer.removed_claims) == 1 and "5 incidents" in answer.removed_claims[0]
    assert (answer.as_of, answer.build_id, answer.caveats) == ("2026-08-31", "b-test", ["Scores are saved."])
    (answerer,) = client.runner_calls
    names = [tool.name for tool in answerer["tools"]]
    assert {"cypher", "sparql", "recall_investigations", "find_operator", "rank_operators"} <= set(names)
    assert "save_investigation" not in names and answerer["output_config"] == {"effort": "medium"}
    assert "prefer" in answerer["system"][0]["text"].lower()  # the domain tools come first (D9)
    assert all(call["output_config"]["effort"] == "high" for call in client.create_calls)
    assert client.create_calls[0]["output_config"]["format"]["schema"]["properties"]["result"]
    assert "claim 2" in json.dumps(client.create_calls[1]["messages"])


def test_tool_turns_are_guarded_with_a_real_estimate_and_the_last_is_not(tmp_path, monkeypatch):
    seen, checked = [], []
    monkeypatch.setattr(spend, "guard", lambda estimate, purpose: seen.append(estimate))
    monkeypatch.setattr(single.calls, "refuse_forbidden", checked.append)
    client = FakeClient([], uses=[("rank_operators", RANK_TX)] * 2, notes="notes")
    trace = Trace("test-run", "investigation", traces_dir=tmp_path)
    notes = over_mcp(lambda box: single.investigate("q", "TX", "hl", box, client, EvidenceLedger(), trace))
    assert notes == "notes" and len(seen) == 3  # the first turn, then two that continue; none after the final message
    assert all(estimate > spend.estimate(1000, 16000, single.MODEL) * 0.99 for estimate in seen)
    assert checked == client.runner_calls  # the runner's parameters go through the same refusal as every call


def test_a_failed_save_keeps_the_brief(tmp_path, monkeypatch):
    monkeypatch.setattr(spend, "USAGE_LOG", tmp_path / "llm-usage.jsonl")
    good = ranked_unit([Reason(text="A score of 9.5", evidence=["E1"])])
    client = FakeClient([drafted(good)], uses=[("rank_operators", RANK_TX)])

    async def work(box):
        async def reset(*args, **kwargs):
            raise ConnectionResetError("the connection to the database was reset")

        box.save = reset  # a transport error, not a refusal
        return await single.run_brief("Which units first?", "TX", "hl", client=client, tools=box)

    with pytest.warns(RuntimeWarning, match="was reset"):
        brief = over_mcp(work)
    assert brief.investigation is None and [reason.text for reason in brief.ranking[0].reasons] == ["A score of 9.5"]


def test_a_finished_investigation_is_never_discarded_by_the_guard(tmp_path, monkeypatch):
    guarded = []

    def guard(estimate, purpose):  # passes the first turn, then the stop is reached
        guarded.append(estimate)
        if len(guarded) > 1:
            raise spend.BudgetExceeded("the stop is reached")

    monkeypatch.setattr(spend, "guard", guard)
    client = FakeClient([], notes="notes")
    trace = Trace("test-run", "investigation", traces_dir=tmp_path)
    # the only message is the final one: its cost is logged, then no guard runs, so the notes come back
    assert over_mcp(lambda box: single.investigate("q", "TX", "hl", box, client, EvidenceLedger(), trace)) == "notes"
    assert len(guarded) == 1  # the first turn's, before anything was sent


def test_an_unknown_model_ends_the_brief_with_one_line(monkeypatch, capsys):
    from phmsa_kg import cli
    from phmsa_kg.llm import pricing

    def unknown(*args, **kwargs):
        raise pricing.UnknownModel("No prices for model 'claude-nope'")

    monkeypatch.setattr(single, "run_brief", unknown)
    monkeypatch.setattr(single, "answer", unknown)
    assert cli.brief_command(SimpleNamespace(state="TX", system="hl", setup="single", judge=False)) == 1
    assert capsys.readouterr().err.strip() == "No prices for model 'claude-nope'"
    assert cli.investigate_command(SimpleNamespace(question="Which?", as_of=None, setup="single")) == 1
    assert capsys.readouterr().err.strip() == "No prices for model 'claude-nope'"


@pytest.mark.llm
def test_brief_end_to_end(monkeypatch):
    neo4j = pytest.importorskip("neo4j")
    from phmsa_kg import config
    monkeypatch.delenv("PHMSA_KG_CACHE_DIR")  # the live test spends from the real, shared log
    monkeypatch.setattr(spend, "USAGE_LOG", config.cache_dir() / "llm-usage.jsonl")
    from phmsa_kg.llm.trace import new_run_id

    client = single.make_async_client()
    if not client.auth_headers:
        pytest.skip("no Anthropic credentials (set ANTHROPIC_API_KEY in the environment or .env)")
    uri, user, password = config.neo4j_settings()
    try:
        driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))
        driver.verify_connectivity()
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        pytest.skip(f"Neo4j is not reachable: {exc}")
    with driver:  # this test reads the loaded database, saves one investigation and deletes it again
        with driver.session() as session:
            builds = session.run("MATCH (b:Build {project: 'phmsa-kg'}) RETURN count(b) AS n").single()["n"]
            ranked = session.run("MATCH (a:RiskAssessment {state: 'TX', system: 'hl'}) RETURN count(a) AS n"
                                 ).single()["n"]
        if not builds:
            pytest.skip("Neo4j holds no build (run make build)")
        if not ranked:
            pytest.skip("Neo4j holds no saved ranking for TX hl (run phmsa-kg backtest, then rank --save)")
        ledger = EvidenceLedger()
        before = spend.spent()

        async def go():  # over MCP: the domain server runs as `phmsa-kg mcp serve`, over stdio
            async with mcp_client.open_tools() as box:
                return await single.run_brief(single.default_question("TX", "hl"), "TX", "hl", client=client,
                                              tools=box, ledger=ledger, run_id=f"test-{new_run_id()}")

        brief = run(go())
        cost = spend.spent() - before
        try:
            assert brief.investigation and "/investigation/test-" in brief.investigation
            with driver.session() as session:
                saved = session.run("MATCH (i:Investigation {iri: $iri}) RETURN i.question AS q",
                                    iri=brief.investigation).data()
            assert [row["q"] for row in saved] == [brief.question]
        finally:
            with driver.session() as session:
                session.run("MATCH (i:Investigation) WHERE i.iri = $iri DETACH DELETE i",
                            iri=brief.investigation).consume()
    assert len(brief.ranking) >= 3
    assert check_citations(brief, ledger) == []
    assert cost < 0.10
