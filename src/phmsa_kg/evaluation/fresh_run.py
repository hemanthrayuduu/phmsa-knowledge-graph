"""The one run of the fresh questions of test 6 (`fresh`), by each setup.

`freeze` writes `benchmark/qa_fresh/frozen.json` once the questions are reviewed: the models, the prompts, the tools and
a checksum of every file an answer or a score depends on. `run` refuses when any of them has changed since, so nothing
can be tuned to these questions and then run again. It also refuses a question a setup has already answered: starting
again after a stop asks only what wasn't reached.

`results/<setup>.jsonl` holds each answer's structured result and score. The words of an answer (claims and caveats)
are in it only for the four questions scored on their words; every answer in full stays in the cache folder.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import statistics
import time
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from phmsa_kg import config
from phmsa_kg.evaluation import fresh, qa
from phmsa_kg.llm import spend
from phmsa_kg.llm.trace import new_run_id

PACKAGE = config.ROOT / "src" / "phmsa_kg"
FROZEN_CODE = ("agents/**/*.py", "agents/prompts/*.md", "llm/*.py", "mcp_server/*.py", "analytics/*.py", "embed.py",
               "config.py", "evaluation/baseline.py", "evaluation/scoring.py", "evaluation/qa.py", "evaluation/fresh.py",
               "evaluation/fresh_run.py", "evaluation/prompts/baseline-*.md", "evaluation/prompts/hybrid-*.md")
FROZEN_QUESTIONS = ("questions.jsonl", "gold.json", "scoring.md", "review.csv", "queries/*.cypher")
PACKAGES = ("anthropic", "mcp", "neo4j", "fastembed", "rdflib")
SCORED_ON_WORDS = ("unanswerable", "ambiguous")
GROUPS = (*(f"cq{n}" for n in range(1, 9)), "join", "unanswerable", "ambiguous")


class NotFrozen(RuntimeError):
    """The files an answer or a score depends on aren't the frozen ones."""


# --- the freeze ---

def _checksums(folder: Path, patterns: Iterable[str]) -> dict[str, str]:
    paths = sorted({path for pattern in patterns for path in folder.glob(pattern)})
    return {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()[:16] for path in paths}


def state(folder: Path) -> dict[str, Any]:
    """What a run depends on, as it is now."""
    from phmsa_kg import embed
    from phmsa_kg.agents import single, specialists, supervisor
    from phmsa_kg.evaluation import baseline

    prompts = [single.INVESTIGATOR, single.ANSWERER, supervisor.VERSION, *specialists.PROMPT_OF.values(),
               baseline.VERSION, baseline.HYBRID_VERSION]
    return {"models": {"agents": single.MODEL, "baselines": baseline.MODEL, "embeddings": embed.MODEL_ID,
                       "embeddings revision": embed.model_revision()},
            "prompts": prompts,
            "packages": {name: importlib.metadata.version(name) for name in PACKAGES},
            "questions": _checksums(folder, FROZEN_QUESTIONS), "code": _checksums(PACKAGE, FROZEN_CODE)}


def freeze(folder: Path, tools: list[str]) -> Path:
    """Write the freeze, once: there is no second one after a setup has answered a question."""
    if any((folder / "results").glob("*.jsonl")):
        raise NotFrozen("A setup has already answered fresh questions, so the freeze can't be written again.")
    path = folder / "frozen.json"
    path.write_text(json.dumps({"frozen_at": datetime.now(UTC).isoformat(timespec="seconds"), "tools": sorted(tools),
                                **state(folder)}, indent=1) + "\n")
    return path


def _flat(parts: Mapping[str, Any]) -> dict[str, Any]:
    return {f"{part}/{name}" if name else part: value for part, held in parts.items()
            for name, value in (held.items() if isinstance(held, dict) else [("", held)])}


def check_frozen(folder: Path) -> None:
    path = folder / "frozen.json"
    if not path.exists():
        raise NotFrozen("Nothing is frozen yet: run `python -m phmsa_kg.evaluation.fresh_run freeze` first.")
    frozen, now = _flat(json.loads(path.read_text())), _flat(state(folder))
    changed = sorted(name for name in now.keys() | (frozen.keys() - {"frozen_at", "tools"}) if now.get(name) != frozen.get(name))
    if changed:
        raise NotFrozen(f"Changed since the freeze: {', '.join(changed)}")


# --- the run ---

def load_questions(folder: Path) -> list[fresh.FreshQuestion]:
    return [fresh.FreshQuestion.model_validate_json(line)
            for line in (folder / "questions.jsonl").read_text().splitlines()]


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


async def answer_all(setup: str, questions: list[fresh.FreshQuestion], gold: Mapping[str, Any], answer: qa.Answerer,
                     out: Path, full: Path) -> None:
    """Ask each question that `out` has no line for, score the answer, and add its line. An error scores 0. After
    several errors in a row the run stops, and the questions not reached can still be asked."""
    done = {line["id"] for line in _lines(out)}
    errors_in_a_row = 0
    for path in (out, full):
        path.parent.mkdir(parents=True, exist_ok=True)
    with spend.purpose_as(qa.PURPOSE), out.open("a") as results, full.open("a") as answers:
        for q in questions:
            if q.id in done:
                continue
            if errors_in_a_row >= qa.MAX_ERRORS_IN_A_ROW:
                raise qa.RunAborted(f"{errors_in_a_row} questions in a row ended in an error, so the run stopped.")
            run_id, started, accuracy = new_run_id(), time.monotonic(), 0.0
            given: dict[str, Any] | None = None
            error: str | None = None
            try:
                given = (await answer(q.question, run_id)).model_dump()
                accuracy = fresh.score(given, gold["questions"][q.id])
            except spend.BudgetExceeded:
                raise  # the question wasn't answered, and has no line
            except Exception as failure:  # noqa: BLE001  a question that ends in an error scores 0
                error = f"{type(failure).__name__}: {failure}"
            errors_in_a_row = errors_in_a_row + 1 if error else 0
            line = {"id": q.id, "set": q.set, "type": q.type, "kind": q.kind, "setup": setup, "run_id": run_id,
                    "accuracy": accuracy, "cost": qa.cost_of(run_id), "latency_s": round(time.monotonic() - started, 3),
                    "error": error, "result": given and given["result"],
                    "removed_claims": len(given["removed_claims"]) if given else 0,
                    "result_removed": any(r.startswith("result ") for r in given["removed_claims"]) if given else False,
                    "build_id": given["build_id"] if given else gold["build"],
                    "at": datetime.now(UTC).isoformat(timespec="seconds")}
            if given and q.kind in SCORED_ON_WORDS:
                line["words"] = {"claims": [claim["text"] for claim in given["claims"]], "caveats": given["caveats"]}
            answers.write(json.dumps({"id": q.id, "run_id": run_id, "answer": given, "error": error}) + "\n")
            answers.flush()
            results.write(json.dumps(line) + "\n")
            results.flush()


def run(setup: str, *, driver: Any, folder: Path = fresh.DIR, answer: qa.Answerer | None = None,
        full: Path | None = None) -> Path:
    """The setup's one run. Refuses unless everything is as frozen and Neo4j holds the pinned build. `answer` stands in
    for the setup in tests."""
    if setup not in qa.SETUPS:
        raise ValueError(f"setup must be one of {', '.join(qa.SETUPS)}, not {setup!r}")
    check_frozen(folder)
    gold = json.loads((folder / "gold.json").read_text())
    qa.check_pinned(driver, gold)
    questions, out = load_questions(folder), folder / "results" / f"{setup}.jsonl"
    full = full or config.cache_dir() / "qa-fresh" / f"{setup}.jsonl"
    if {q.id for q in questions} <= {line["id"] for line in _lines(out)}:
        raise NotFrozen(f"{setup} has answered every fresh question already, and it runs only once.")

    async def go() -> None:
        if answer is not None:
            await answer_all(setup, questions, gold, answer, out, full)
            return
        async with qa.answering(setup, driver) as real:
            await answer_all(setup, questions, gold, real, out, full)

    asyncio.run(go())
    return out


# --- the figures ---

def summary(folder: Path = fresh.DIR) -> dict[str, dict[str, Any]]:
    """For each setup that ran: the mean score of the standard and of the hard set, and of each type; the cost, the
    median time, the empty results (left empty, or taken away by the citation check) and the errors."""
    found = {}
    for setup in qa.SETUPS:
        if lines := _lines(folder / "results" / f"{setup}.jsonl"):
            def mean(key: str, value: str, rows: list[dict[str, Any]] = lines) -> float:
                return statistics.mean(row["accuracy"] for row in rows if row[key] == value)

            found[setup] = {
                "questions": len(lines), "standard": mean("set", "standard"), "hard": mean("set", "hard"),
                "types": {group: mean("type", group) for group in GROUPS},
                "cost": sum(row["cost"] for row in lines),
                "median_s": statistics.median(row["latency_s"] for row in lines),
                "empty": sum(row["result"] is None or (not row["result"]["items"] and row["result"]["value"] is None)
                             for row in lines),
                "errors": sum(row["error"] is not None for row in lines)}
    return found


def main() -> None:
    import neo4j

    parser = argparse.ArgumentParser(description="The fresh questions of test 6: freeze the setups, run each one once, "
                                                 "and show the scores.")
    parser.add_argument("what", choices=["freeze", "run", "scores"])
    parser.add_argument("--setup", choices=qa.SETUPS)
    options = parser.parse_args()
    if options.what == "freeze":
        async def names() -> list[str]:
            from phmsa_kg.agents.mcp_client import open_tools

            async with open_tools() as tools:
                return list(tools.tools)

        print(f"Wrote {freeze(fresh.DIR, asyncio.run(names()))}")
    elif options.what == "run":
        if options.setup is None:
            parser.error("run needs --setup")
        uri, user, password = config.neo4j_settings()
        with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
            print(f"Wrote {run(options.setup, driver=driver)}")
    else:
        print(json.dumps(summary(), indent=1))


if __name__ == "__main__":
    main()
