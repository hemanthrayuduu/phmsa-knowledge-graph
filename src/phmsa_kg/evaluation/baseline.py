"""The plain vector-search baseline of test 6: no graph, no tools, one model call.

The question is embedded with the local model, the nearest chunks come from the two Neo4j vector indexes (incident
narratives and rule text), and one call at effort medium writes the answer in the same `Answer` schema the agents use.
The retrieved chunks are its evidence ledger, so it can cite only those, and the same checks run on what it writes:
a claim that cites a chunk it wasn't given, or states what its chunks don't show, is removed.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anthropic
from pydantic import ValidationError

from phmsa_kg import config
from phmsa_kg.agents.brief import Answer, AnswerDraft, check_answer, strip_answer
from phmsa_kg.agents.ledger import UNKNOWN, EvidenceLedger
from phmsa_kg.agents.single import AgentFailed
from phmsa_kg.analytics.graph import AS_OF_LATEST
from phmsa_kg.embed import Embedder
from phmsa_kg.llm import calls
from phmsa_kg.llm.trace import Trace, new_run_id
from phmsa_kg.load.neo4j_loader import PROJECT, VECTOR_INDEXES

MODEL = "claude-haiku-5-5"
PURPOSE = "qa"
VERSION = "baseline-v1"  # the prompt's file name, and its version in every trace
PROMPTS = Path(__file__).parent / "prompts"
EFFORT = "medium"
MAX_TOKENS = 4000
CACHE = {"type": "ephemeral"}

NEAREST = "CALL db.index.vector.queryNodes($index, $k, $vector) YIELD node, score " \
          "RETURN node.iri AS iri, node.text AS text, score"
BUILD = "MATCH (b:Build {project: $project}) RETURN b.id AS id"


def nearest_chunks(driver: Any, vector: list[float], k: int) -> list[dict[str, Any]]:
    """The `k` chunks nearest to `vector` across both indexes, the nearest first (equal scores by IRI)."""
    found: list[dict[str, Any]] = []
    with driver.session() as session:
        for index in VECTOR_INDEXES:
            found += [{**dict(row), "index": index} for row in session.run(NEAREST, {"index": index, "k": k,
                                                                                      "vector": vector})]
    found.sort(key=lambda row: (-row["score"], row["iri"]))
    return found[:k]


def build_id(driver: Any) -> str:
    with driver.session() as session:
        rows = [dict(row) for row in session.run(BUILD, {"project": PROJECT})]
    return str(rows[0]["id"]) if rows else UNKNOWN


def _ledger_of(chunks: list[dict[str, Any]], question: str, build: str, ledger: EvidenceLedger) -> EvidenceLedger:
    if ledger.build_id == UNKNOWN:
        ledger.build_id = build
    now = datetime.now(UTC).isoformat(timespec="seconds")
    for chunk in chunks:
        ledger.record({"tool": "vector_search", "arguments": {"index": chunk["index"], "k": len(chunks)},
                       "build_id": build, "sources": [chunk["iri"]], "retrieved_at": now,
                       "values": {"iri": chunk["iri"], "index": chunk["index"], "score": chunk["score"],
                                  "text": chunk["text"]}})
    return ledger


async def vector_answer(question: str, k: int = 8, *, client: Any = None, driver: Any = None,
                        embedder: Embedder | None = None, ledger: EvidenceLedger | None = None,
                        run_id: str | None = None) -> Answer:
    """Answer `question` from its `k` nearest chunks, with one model call. Raises AgentFailed when the reply doesn't
    fit the schema, and the model-call errors of `phmsa_kg.llm.calls` (a refusal, a cut-off) after logging them."""
    if embedder is None:
        from phmsa_kg.embed import LocalEmbedder

        embedder = LocalEmbedder()
    if client is None:
        client = calls.make_async_client()
    if driver is None:
        import neo4j

        uri, user, password = config.neo4j_settings()
        with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as opened:
            return await vector_answer(question, k, client=client, driver=opened, embedder=embedder, ledger=ledger,
                                       run_id=run_id)
    ledger = ledger if ledger is not None else EvidenceLedger()
    build = build_id(driver)
    chunks = nearest_chunks(driver, embedder.embed([question])[0], k)
    _ledger_of(chunks, question, build, ledger)
    trace = Trace(run_id or new_run_id(), PURPOSE, build_id=build)
    content = (f"Question: {question}\n\nAs of: {AS_OF_LATEST.isoformat()}\n\nEvidence ledger (JSON):\n"
               + json.dumps([item.model_dump() for item in ledger.items]))
    try:
        response = await calls.acreate(
            client, purpose=PURPOSE, role="baseline", trace=trace, prompt_version=VERSION, model=MODEL,
            max_tokens=MAX_TOKENS, system=[{"type": "text", "text": (PROMPTS / f"{VERSION}.md").read_text(),
                                            "cache_control": CACHE}],
            messages=[{"role": "user", "content": content}],
            output_config={"effort": EFFORT,
                           "format": {"type": "json_schema", "schema": anthropic.transform_schema(AnswerDraft)}})
    except calls.LLMFailure as failure:
        raise AgentFailed(f"The baseline stopped without a usable answer: {failure}") from failure
    try:
        draft = AnswerDraft.model_validate_json(calls.text_of(response))
    except ValidationError as invalid:
        raise AgentFailed(f"The baseline's reply doesn't fit its schema: {invalid}") from invalid
    return strip_answer(draft, check_answer(draft, ledger), as_of=AS_OF_LATEST.isoformat(), build_id=ledger.build_id)
