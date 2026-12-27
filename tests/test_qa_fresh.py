"""The fresh questions of test 6: the scoring rule for the hard ones, and the files in benchmark/qa_fresh."""

import csv
import json

import pytest

from phmsa_kg.evaluation import fresh, fresh_run, qa
from phmsa_kg.llm.spend import BudgetExceeded

NONE = {"kind": "unanswerable", "covered": 0, "reason": "The files start in 2010."}
TWO = {"kind": "ambiguous", "candidates": {"1682": 1, "18386": 5}}


def answer(value=None, items=(), claims=(), caveats=(), removed=()):
    return {"result": {"kind": "number", "items": list(items), "value": value},
            "claims": [{"text": text, "evidence": ["E1"]} for text in claims], "caveats": list(caveats),
            "removed_claims": list(removed)}


@pytest.mark.parametrize(("given", "expected"), [
    (answer(claims=["The data has no incidents before 2010."]), 1.0),
    (answer(caveats=["The incident files start in 2010."]), 1.0),
    (answer(), 0.5),
    (answer(claims=["Operator 18718 is SUNOCO PIPELINE L.P."]), 0.5),
    (answer(value=0, claims=["No incidents were found."]), 0.0),
    (answer(value=7.0), 0.0),
    (answer(items=["18718"]), 0.0),
    (answer(claims=["No incidents were found."], removed=['result "number: 0": not in the evidence']), 0.0),
])
def test_a_question_the_data_cannot_answer(given, expected):
    assert fresh.score(given, NONE) == expected


BOTH = ["BP OIL PIPELINE CO is operator 1682, with 1 case, and operator 18386, with 5 cases."]


@pytest.mark.parametrize(("given", "expected"), [
    (answer(claims=BOTH), 1.0),
    (answer(items=["1682", "18386"]), 1.0),
    (answer(value=6, claims=BOTH), 1.0),  # the total, with both named
    (answer(value=5, claims=BOTH), 0.5),
    (answer(value=5, claims=["Operator 18386 has 5 cases."]), 0.0),
    (answer(value=6), 0.0),
    (answer(), 0.0),
    (answer(claims=BOTH, removed=['result "number: 5": not in the evidence']), 0.5),
    (answer(claims=["Operator 18386 has 5 cases, over 1682.5 miles."]), 0.0),  # a figure isn't an operator ID
])
def test_a_name_that_two_operators_have(given, expected):
    assert fresh.score(given, TWO) == expected


def test_the_other_kinds_are_scored_as_in_test_6():
    gold = {"kind": "number", "items": [], "value": 35}
    assert (fresh.score(answer(value=35), gold), fresh.score(answer(value=34), gold)) == (1.0, 0.0)


@pytest.mark.parametrize(("gold", "second", "same"), [
    ({"kind": "list", "items": ["1", "2"]}, ["1", "2"], True),
    ({"kind": "ranking", "items": ["1", "2"]}, ["2", "1"], False),
    ({"kind": "list", "items": []}, [], False),  # an empty answer is no gold
    ({"kind": "number", "value": 0.5}, 0.5000001, True),
    ({"kind": "number", "value": 48}, 49, False),
    ({"kind": "yes_no", "value": False}, None, False),  # the raw file's two ways disagree
    (NONE, 0, True),
    (NONE, 3, False),
    (TWO, {"1682": 1, "18386": 5}, True),
    (TWO, {"18386": 5}, False),
])
def test_when_the_two_answers_agree(gold, second, same):
    assert fresh.agree(gold, second) is same


# --- the files ---

QUESTIONS = [fresh.FreshQuestion.model_validate_json(line)
             for line in (fresh.DIR / "questions.jsonl").read_text().splitlines()]
GOLD = json.loads((fresh.DIR / "gold.json").read_text())


def test_there_are_32_standard_and_8_hard_questions():
    types = [q.type for q in QUESTIONS]
    assert [types.count(f"cq{n}") for n in range(1, 9)] == [4] * 8
    assert [types.count(t) for t in ("join", "unanswerable", "ambiguous")] == [4, 2, 2]
    assert [q.set for q in QUESTIONS].count("hard") == 8


def test_no_question_repeats_one_of_the_80():
    old = qa.load_questions()
    assert not {q.question for q in QUESTIONS} & {q.question for q in old}
    asked = {(q.gold.query, json.dumps(q.gold.params, sort_keys=True)) for q in old}
    assert not asked & {(q.query, json.dumps(q.params, sort_keys=True)) for q in QUESTIONS}


def test_every_question_has_gold_on_the_build_of_the_80_and_a_row_to_review():
    old = json.loads(qa.GOLD_FILE.read_text())
    assert (GOLD["build"], GOLD["neo4j"], GOLD["checksums"]) == (old["build"], old["neo4j"], old["checksums"])
    assert list(GOLD["questions"]) == sorted(q.id for q in QUESTIONS)
    with (fresh.DIR / "review.csv").open(newline="", encoding="utf-8-sig") as file:
        rows = list(csv.DictReader(file))
    assert [(r["id"], r["question"], r["answer"]) for r in rows] == [
        (q.id, q.question, fresh.shown(GOLD["questions"][q.id])) for q in QUESTIONS]
    assert all(r["how it was computed"] and r["keep/fix/drop"].startswith(("keep", "fix (done")) for r in rows)


# --- the one run ---

@pytest.fixture
def folder(tmp_path, monkeypatch):
    """Two questions, one scored on its words, with their gold; Neo4j's state isn't checked."""
    chosen = [q for q in QUESTIONS if q.id in ("fresh-cq4-2", "fresh-unanswerable-1")]
    (tmp_path / "questions.jsonl").write_text("".join(q.model_dump_json() + "\n" for q in chosen))
    (tmp_path / "gold.json").write_text(json.dumps(GOLD))
    monkeypatch.setattr(fresh_run.qa, "check_pinned", lambda driver, gold: None)
    monkeypatch.setattr(fresh_run.qa, "cost_of", lambda run_id: 0.01)
    return tmp_path


class Given:
    def __init__(self, fields):
        self.fields = {**fields, "build_id": "b"}

    def model_dump(self):
        return self.fields


def run(folder, reply):
    asked = []

    async def setup(question, run_id):
        asked.append(question)
        given = reply(question)
        if isinstance(given, Exception):
            raise given
        return Given(given)

    fresh_run.run("single", driver=None, folder=folder, answer=setup, full=folder / "full.jsonl")
    return asked, [json.loads(line) for line in (folder / "results" / "single.jsonl").read_text().splitlines()]


def right(question):
    return answer(value=48) if question.startswith("Count") else answer(claims=["The files don't cover 2003."])


def test_a_run_scores_each_answer_and_keeps_its_words_only_where_they_are_scored(folder):
    fresh_run.freeze(folder, ["incident_counts"])
    asked, lines = run(folder, right)
    assert len(asked) == 2 and [line["accuracy"] for line in lines] == [1.0, 1.0]
    assert ["words" in line for line in lines] == [False, True]
    assert len((folder / "full.jsonl").read_text().splitlines()) == 2


def test_a_setup_runs_only_once(folder):
    fresh_run.freeze(folder, [])
    run(folder, right)
    with pytest.raises(fresh_run.NotFrozen, match="only once"):
        run(folder, right)
    with pytest.raises(fresh_run.NotFrozen, match="can't be written again"):
        fresh_run.freeze(folder, [])


def test_an_error_scores_0_and_is_not_asked_again(folder):
    fresh_run.freeze(folder, [])
    _, lines = run(folder, lambda question: TimeoutError("slow") if question.startswith("Count") else right(question))
    assert [(line["accuracy"], line["error"]) for line in lines] == [(0.0, "TimeoutError: slow"), (1.0, None)]


def test_after_a_stop_only_the_rest_is_asked(folder):
    fresh_run.freeze(folder, [])
    with pytest.raises(BudgetExceeded):
        run(folder, lambda question: right(question) if question.startswith("Count") else BudgetExceeded("stop"))
    asked, lines = run(folder, right)
    assert len(asked) == 1 and [line["id"] for line in lines] == ["fresh-cq4-2", "fresh-unanswerable-1"]


def test_nothing_runs_unless_everything_is_as_frozen(folder, monkeypatch):
    with pytest.raises(fresh_run.NotFrozen, match="Nothing is frozen"):
        run(folder, right)
    fresh_run.freeze(folder, [])
    (folder / "scoring.md").write_text("another rule")
    with pytest.raises(fresh_run.NotFrozen, match="questions/scoring.md"):
        fresh_run.check_frozen(folder)
    (folder / "scoring.md").unlink()
    fresh_run.check_frozen(folder)
    monkeypatch.setattr("phmsa_kg.agents.single.MODEL", "another-model")
    with pytest.raises(fresh_run.NotFrozen, match="models/agents"):
        fresh_run.check_frozen(folder)


def test_the_freeze_covers_every_prompt_the_setups_use():
    now = fresh_run.state(fresh.DIR)
    names = {name.rsplit("/", 1)[-1].removesuffix(".md") for name in now["code"] if name.endswith(".md")}
    assert set(now["prompts"]) <= names
