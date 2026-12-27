"""Test 6: question answering against gold answers from one fixed build.

`benchmark/qa/questions.jsonl` holds 80 questions, 10 for each of CQ1 to CQ8, drafted by code from the gold queries in
`benchmark/qa/queries` (see `drafting`) and reviewed by the maintainer (`review`: pending, keep, fix or drop).
`benchmark/qa/gold.json` holds each question's gold answer, computed from those queries on the demo database and pinned
to one build: the build ID, Neo4j's build marker, and checksums of what the build doesn't fix by itself (the saved
look-alikes, communities and risk assessments). `run` refuses when Neo4j holds anything else, and `pin` writes the file
again after a rebuild and says which questions' gold changed, so the maintainer re-reviews only those.

A gold query returns one column. `list` and `ranking` questions get `item` (a ranking keeps the rows' order),
`number` and `yes_no` questions get `value`. Scoring is in `scoring`, in code.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from phmsa_kg import config
from phmsa_kg.evaluation.scoring import score
from phmsa_kg.llm import spend
from phmsa_kg.llm.trace import new_run_id
from phmsa_kg.load.neo4j_loader import PROJECT

QA_DIR = config.ROOT / "benchmark" / "qa"
QUESTIONS_FILE = QA_DIR / "questions.jsonl"
QUERIES_DIR = QA_DIR / "queries"
GOLD_FILE = config.GOLD_FILE
RESULTS_DIR = QA_DIR / "results"
SETUPS = ("vector", "hybrid", "single", "multi")
SUBSETS = ("dev", "full")
PURPOSE = "qa"
DEV_PER_CQ = 2


class GoldQuery(BaseModel):
    query: str  # a file in benchmark/qa/queries
    params: dict[str, Any]
    evidence: str | None = None  # a query for what supports the answer: kept in the gold, never scored
    places: int | None = None  # the decimal places a rate question states, which widens the number rule


class Question(BaseModel):
    id: str
    cq: int
    question: str
    kind: Literal["list", "number", "yes_no", "ranking"]
    gold: GoldQuery
    review: Literal["pending", "keep", "fix", "drop"] = "pending"


class WrongBuild(RuntimeError):
    """Neo4j holds a build, or saved look-alikes, communities or assessments, other than the ones the gold answers were
    pinned to."""


class RunAborted(RuntimeError):
    """Questions failed one after another, so the run stopped rather than score the rest 0."""


class GoldError(RuntimeError):
    """A gold query didn't return the one column, in the number of rows, its question's kind needs."""


def load_questions(path: Path | None = None) -> list[Question]:
    path = path or QUESTIONS_FILE
    return [Question.model_validate_json(line) for line in path.read_text().splitlines() if line.strip()]


def write_questions(questions: list[Question], path: Path | None = None) -> None:
    path = path or QUESTIONS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(q.model_dump_json() + "\n" for q in questions))


def dev_subset(questions: list[Question]) -> list[Question]:
    """The development subset: two questions for each CQ, the two whose IDs hash lowest. Chosen by hash, so it doesn't
    depend on the order of the file."""
    def key(q: Question) -> str:
        return hashlib.sha256(q.id.encode()).hexdigest()

    return sorted((q for cq in sorted({q.cq for q in questions})
                   for q in sorted((q for q in questions if q.cq == cq), key=key)[:DEV_PER_CQ]),
                  key=lambda q: q.id)


# --- gold answers ---

def _rows(driver: Any, query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    with driver.session() as session:
        return [dict(row) for row in session.run(query, params or {})]


def compute_gold(driver: Any, question: Question, queries_dir: Path | None = None) -> dict[str, Any]:
    """Run the question's gold query and reduce its rows to `{"kind", "items", "value"}`: a list's items are the sorted
    distinct values of `item`, a ranking's the values in row order, a number's or a yes or no's value the first row's
    `value`. A question with an `evidence` query also gets `evidence`, that query's `item` values in row order; a rate
    question with `places` gets `places`. Raises GoldError for an empty list or ranking, or a missing value."""
    text = ((queries_dir or QUERIES_DIR) / question.gold.query).read_text()
    rows = _rows(driver, text, question.gold.params)
    kind = question.kind
    if kind in ("list", "ranking"):
        items = [str(row["item"]) for row in rows]
        if not items:
            raise GoldError(f"{question.id}: {question.gold.query} returned no rows")
        gold: dict[str, Any] = {"kind": kind, "items": sorted(set(items)) if kind == "list" else items, "value": None}
        if question.gold.evidence:
            evidence_text = ((queries_dir or QUERIES_DIR) / question.gold.evidence).read_text()
            gold["evidence"] = [str(row["item"]) for row in _rows(driver, evidence_text, question.gold.params)]
        return gold
    value = rows[0].get("value") if rows else None
    if value is None or (kind == "yes_no") != isinstance(value, bool):
        raise GoldError(f"{question.id}: {question.gold.query} returned {value!r} for a {kind} question")
    gold = {"kind": kind, "items": [], "value": value}
    if question.gold.places is not None and kind == "number":
        gold["places"] = question.gold.places
    return gold


_CHECKSUMS = {
    "lookalikes": "MATCH (a:Operator)-[r:SIMILAR_TO]->(b:Operator) RETURN a.operator_id AS a, b.operator_id AS b, "
                  "r.rank AS rank, r.score AS score, toString(r.as_of) AS as_of ORDER BY a, rank, b",
    "communities": "MATCH (c:Community) OPTIONAL MATCH (o:Operator)-[:IN_COMMUNITY]->(c) WITH c, o ORDER BY "
                   "o.operator_id RETURN c.iri AS iri, c.size AS size, collect(o.operator_id) AS members ORDER BY iri",
    "assessments": "MATCH (a:RiskAssessment) RETURN a.iri AS iri, a.rank AS rank, a.score AS score, "
                   "a.sig_count AS sig_count ORDER BY iri",
}
_BUILD = "MATCH (b:Build {project: $project}) RETURN b.id AS id, toString(b.loaded_at) AS loaded_at"


def _canonical(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, dict):
        return {key: _canonical(inner) for key, inner in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_canonical(inner) for inner in value]
    return value


def checksum(rows: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(_canonical(rows), sort_keys=True, default=str).encode()).hexdigest()[:16]


def current_state(driver: Any) -> dict[str, Any]:
    """What the database holds now: its build ID and when it was loaded (Neo4j's build marker), and the checksums of
    the saved look-alikes, communities and risk assessments."""
    marker = _rows(driver, _BUILD, {"project": PROJECT})
    return {"build": marker[0]["id"] if marker else None, "loaded_at": marker[0]["loaded_at"] if marker else None,
            "checksums": {name: checksum(_rows(driver, query)) for name, query in _CHECKSUMS.items()}}


def check_pinned(driver: Any, gold: dict[str, Any]) -> None:
    """Raise WrongBuild unless the database holds the pinned build and the pinned look-alikes, communities and
    assessments."""
    now = current_state(driver)
    if now["build"] != gold["build"]:
        raise WrongBuild(f"Neo4j holds {now['build']}, but the gold answers are pinned to {gold['build']}. Restore "
                         "that build, or run make demo-db and phmsa-kg eval qa --pin, then review the questions "
                         "whose gold changed.")
    pinned_load = (gold.get("neo4j") or {}).get("loaded_at")
    if pinned_load is not None and now["loaded_at"] != pinned_load:
        raise WrongBuild(f"Neo4j holds build {now['build']} loaded at {now['loaded_at']}, but the gold answers were "
                         f"pinned when it was loaded at {pinned_load}: the database was reloaded under the same "
                         "build ID. Run phmsa-kg eval qa --pin and review the questions whose gold changed.")
    stale = [name for name, value in gold["checksums"].items() if now["checksums"].get(name) != value]
    if stale:
        raise WrongBuild(f"The saved {', '.join(stale)} in Neo4j differ from the ones pinned with build "
                         f"{gold['build']} (a rebuild and a new save shift them). Run phmsa-kg eval qa --pin and "
                         "review the questions whose gold changed.")


@dataclass
class PinReport:
    build: str
    questions: int
    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    reset: list[str] = field(default_factory=list)  # reviewed questions put back to pending
    build_changed: tuple[str, str] | None = None  # the build before and after, when it differs

    def lines(self) -> list[str]:
        first = f"Pinned build {self.build}: gold for {self.questions} questions"
        if self.build_changed:
            first += f" (the pin was {self.build_changed[0]})"
        out = [first + "."]
        out.append(f"Changed ({len(self.changed)}), to be re-reviewed: {', '.join(self.changed) or 'none'}")
        if self.reset:
            out.append(f"Review set back to pending ({len(self.reset)}): {', '.join(self.reset)}")
        if self.added:
            out.append(f"Added ({len(self.added)}): {', '.join(self.added)}")
        if self.removed:
            out.append(f"Removed ({len(self.removed)}): {', '.join(self.removed)}")
        return out


def pin(driver: Any, questions: list[Question], path: Path | None = None,
        questions_path: Path | None = None) -> PinReport:
    """Run every gold query on the database and write the gold file: the build ID, Neo4j's build marker, the checksums
    and each question's gold. Returns what changed against the file it replaces. With `questions_path`, every question
    whose gold changed (or is new) that was already reviewed goes back to `review: pending`, and the file is rewritten."""
    path = path or GOLD_FILE
    now = current_state(driver)
    if now["build"] is None:
        raise WrongBuild("Neo4j holds no build: run make demo-db first.")
    gold = {q.id: compute_gold(driver, q) for q in questions}
    before = json.loads(path.read_text()) if path.exists() else {"build": None, "questions": {}}
    report = PinReport(build=now["build"], questions=len(gold),
                       added=[qid for qid in gold if qid not in before["questions"]],
                       changed=[qid for qid, answer in gold.items()
                                if qid in before["questions"] and _canonical(before["questions"][qid]) != _canonical(answer)],
                       removed=[qid for qid in before["questions"] if qid not in gold],
                       build_changed=(before["build"], now["build"]) if before["build"] not in (None, now["build"])
                       else None)
    if questions_path is not None:
        redo = set(report.changed)
        report.reset = [q.id for q in questions if q.id in redo and q.review != "pending"]
        for q in questions:
            if q.id in redo:
                q.review = "pending"
        write_questions(questions, questions_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"build": now["build"], "neo4j": {"build": now["build"], "loaded_at": now["loaded_at"]},
                                "checksums": now["checksums"], "questions": gold}, indent=1, sort_keys=True) + "\n")
    return report


# --- runs ---

Answerer = Callable[[str, str], Awaitable[Any]]  # (question text, run ID) -> Answer


def cost_of(run_id: str) -> float:
    return sum(entry["cost"] for entry in spend.read_log(spend.USAGE_LOG)
               if entry.get("run_id") == run_id and "kind" not in entry)


MAX_ERRORS_IN_A_ROW = 5


async def _run_all(setup: str, questions: list[Question], gold: dict[str, Any], answer: Answerer, out: Path) -> None:
    import time

    errors_in_a_row, error = 0, None
    with spend.purpose_as(PURPOSE), out.open("a") as results:
        for q in questions:
            if errors_in_a_row >= MAX_ERRORS_IN_A_ROW:
                raise RunAborted(f"The run stopped: {MAX_ERRORS_IN_A_ROW} questions in a row failed with an error "
                                 f"(the last: {error}). Check the service and the credentials; the lines written so "
                                 "far are kept.")
            run_id = new_run_id()
            started = time.monotonic()
            result: dict[str, Any] | None = None
            accuracy, error, removed, build = 0.0, None, 0, gold["build"]
            try:
                given = await answer(q.question, run_id)
                result, removed, build = given.result.model_dump(), len(given.removed_claims), given.build_id
                accuracy = score(given.result, gold["questions"][q.id])
            except spend.BudgetExceeded:
                raise
            except Exception as failure:  # noqa: BLE001  a failed question is a wrong answer, and the run goes on
                error = f"{type(failure).__name__}: {failure}"
            errors_in_a_row = errors_in_a_row + 1 if error else 0
            results.write(json.dumps({
                "id": q.id, "cq": q.cq, "kind": q.kind, "setup": setup, "run_id": run_id, "accuracy": accuracy,
                "cost": cost_of(run_id), "latency_s": round(time.monotonic() - started, 3), "error": error,
                "removed_claims": removed, "result": result, "build_id": build,
                "at": datetime.now(UTC).isoformat(timespec="seconds")}) + "\n")
            results.flush()


async def _with_setup(setup: str, questions: list[Question], gold: dict[str, Any], out: Path, driver: Any,
                      client: Any, embedder: Any) -> None:
    """Run every question with the real setup (`answering`)."""
    async with answering(setup, driver, client, embedder) as answer:
        await _run_all(setup, questions, gold, answer, out)


@asynccontextmanager
async def answering(setup: str, driver: Any, client: Any = None, embedder: Any = None) -> AsyncIterator[Answerer]:
    """The real setup, ready to answer: the vector or hybrid baseline over `driver`, or an agent over the domain MCP
    server, opened once for the whole run. No investigation is saved: a run writes nothing to the graph."""
    if client is None:
        from phmsa_kg.llm.calls import make_async_client

        client = make_async_client()
    if setup in ("vector", "hybrid"):
        from phmsa_kg.embed import LocalEmbedder
        from phmsa_kg.evaluation import baseline

        embedder = embedder or LocalEmbedder()
        corpus = baseline.Corpus.load(driver) if setup == "hybrid" else None

        async def retrieval(text: str, run_id: str) -> Any:
            if corpus is not None:
                return await baseline.hybrid_answer(text, client=client, driver=driver, embedder=embedder,
                                                    corpus=corpus, run_id=run_id)
            return await baseline.vector_answer(text, client=client, driver=driver, embedder=embedder, run_id=run_id)

        yield retrieval
        return
    from phmsa_kg.agents import orchestrator, single
    from phmsa_kg.agents.mcp_client import open_tools

    async with open_tools() as tools:
        async def agent(text: str, run_id: str) -> Any:
            if setup == "single":
                return await single.answer(text, client=client, tools=tools, run_id=run_id, save=False)
            return await orchestrator.run_investigation(text, setup="multi", client=client, tools=tools,
                                                        run_id=run_id, save=False)

        yield agent


def run(setup: str, questions: list[Question], *, driver: Any, gold: dict[str, Any] | None = None,
        answer: Answerer | None = None, client: Any = None, embedder: Any = None, out: Path | None = None) -> Path:
    """Answer each question with `setup` (vector, hybrid, single or multi), score it against the pinned gold, and write one
    line a question to a results file: its answer, accuracy, cost (what the usage log holds under the run's ID) and
    latency. Every model call counts under the purpose `qa`, behind the spend guard. Refuses, before any call, when
    the database isn't the pinned build (WrongBuild). A question that fails is a wrong answer with its error; the
    spend stop ends the run, keeping the lines written. `answer` stands in for the setup in tests."""
    if setup not in SETUPS:
        raise ValueError(f"setup must be one of {', '.join(SETUPS)}, not {setup!r}")
    gold = gold if gold is not None else json.loads(GOLD_FILE.read_text())
    check_pinned(driver, gold)
    missing = [q.id for q in questions if q.id not in gold["questions"]]
    if missing:
        raise GoldError(f"no pinned gold for {', '.join(missing)}: run phmsa-kg eval qa --pin")
    out = out or RESULTS_DIR / f"{setup}-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    if answer is not None:
        asyncio.run(_run_all(setup, questions, gold, answer, out))
    else:
        asyncio.run(_with_setup(setup, questions, gold, out, driver, client, embedder))
    return out
