"""The plain vector-search baseline of test 6: no graph, no tools, one model call.

The question is embedded with the local model, the nearest chunks come from the two Neo4j vector indexes (incident
narratives and rule text), and one call at effort medium writes the answer in the same `Answer` schema the agents use.
The retrieved chunks are its evidence ledger, so it can cite only those, and the same checks run on what it writes:
a claim that cites a chunk it wasn't given, or states what its chunks don't show, is removed.

The hybrid baseline is the same call over a better retrieval: a BM25 keyword search and the vector search, merged by
reciprocal rank fusion. Each chunk carries a header naming its document (an incident's report number, system,
operator, date and state; a rule's section number, title and paragraph), which the keyword search indexes and the model
reads. That is what a careful retrieval system would give the model; it still has no graph and no tools.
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
from phmsa_kg.evaluation.keyword import BM25, fuse
from phmsa_kg.llm import calls
from phmsa_kg.llm.trace import Trace, new_run_id
from phmsa_kg.load.neo4j_loader import PROJECT, VECTOR_INDEXES

MODEL = "claude-haiku-5-5"
PURPOSE = "qa"
VERSION = "baseline-v1"  # the prompt's file name, and its version in every trace
HYBRID_VERSION = "hybrid-v1"  # the hybrid baseline's prompt
CANDIDATES = 20  # how many chunks each search hands the fusion
PROMPTS = Path(__file__).parent / "prompts"
EFFORT = "medium"
MAX_TOKENS = 4000
CACHE = {"type": "ephemeral"}

NEAREST = "CALL db.index.vector.queryNodes($index, $k, $vector) YIELD node, score " \
          "RETURN node.iri AS iri, node.text AS text, score"
BUILD = "MATCH (b:Build {project: $project}) RETURN b.id AS id"
NARRATIVE_DOCUMENTS = """
MATCH (i:Incident)-[:HAS_NARRATIVE]->(c:NarrativeChunk)
OPTIONAL MATCH (i)-[:REPORTED_BY]->(o:Operator)
RETURN c.iri AS iri, c.text AS text, i.report_number AS report, i.system AS system, toString(i.date) AS date,
       i.state AS state, o.name AS operator, o.operator_id AS operator_id"""
RULE_DOCUMENTS = """
MATCH (s:Section)-[:HAS_TEXT]->(c:RuleChunk)
RETURN c.iri AS iri, c.text AS text, s.number AS section, s.title AS title, c.paragraph_iri AS paragraph"""
SYSTEM_NAMES = {"hl": "hazardous liquid", "gt": "gas transmission and gathering"}


def nearest_chunks(driver: Any, vector: list[float], k: int) -> list[dict[str, Any]]:
    """The `k` chunks nearest to `vector` across both indexes, the nearest first (equal scores by IRI)."""
    found: list[dict[str, Any]] = []
    with driver.session() as session:
        for index in VECTOR_INDEXES:
            found += [{**dict(row), "index": index} for row in session.run(NEAREST, {"index": index, "k": k,
                                                                                      "vector": vector})]
    found.sort(key=lambda row: (-row["score"], row["iri"]))
    return found[:k]


def narrative_header(row: dict[str, Any]) -> str:
    system = SYSTEM_NAMES.get(row.get("system") or "", row.get("system") or "unknown system")
    operator = row.get("operator") or "an unknown operator"
    operator_id = f" (operator ID {row['operator_id']})" if row.get("operator_id") is not None else ""
    return (f"Incident report {row.get('report')}, {system}, reported by {operator}{operator_id} for "
            f"{row.get('date')} in {row.get('state')}.")


def rule_header(row: dict[str, Any]) -> str:
    paragraph = str(row.get("paragraph") or "").rsplit(f"/{row.get('section')}", 1)[-1].strip("/")
    where = f", paragraph ({')('.join(paragraph.split('/'))})" if paragraph else ""
    title = str(row.get("title") or "").strip().rstrip(".")
    return f"49 CFR {row.get('section')} {title}".rstrip() + f"{where}."


def document_fields(row: dict[str, Any]) -> dict[str, Any]:
    """The header's facts as separate values, as a document store keeps a document's metadata, so the checks can match a
    claim's report number, date or operator ID (they never take digits from inside a sentence)."""
    if row["index"] == "narrative_chunks":
        fields = {"report_number": row.get("report"), "system": row.get("system"), "operator": row.get("operator"),
                  "operator_id": row.get("operator_id"), "date": row.get("date"), "state": row.get("state")}
    else:
        fields = {"section": row.get("section"), "title": row.get("title")}
    return {key: value for key, value in fields.items() if value is not None}


class Corpus:
    """Every chunk with its header, and a BM25 index over both, built once for a run."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.chunks = {row["iri"]: row for row in rows}
        self.index = BM25((row["iri"], f"{row['header']}\n{row['text']}") for row in rows)

    @classmethod
    def load(cls, driver: Any) -> Corpus:
        with driver.session() as session:
            narratives = [{**dict(row), "index": "narrative_chunks"} for row in session.run(NARRATIVE_DOCUMENTS)]
            rules = [{**dict(row), "index": "rule_chunks"} for row in session.run(RULE_DOCUMENTS)]
        return cls([{"iri": row["iri"], "text": row["text"] or "", "index": row["index"],
                     "header": narrative_header(row) if row["index"] == "narrative_chunks" else rule_header(row),
                     "fields": document_fields(row)}
                    for row in narratives + rules])


def hybrid_chunks(driver: Any, corpus: Corpus, question: str, vector: list[float], k: int) -> list[dict[str, Any]]:
    """The `k` chunks of the fused keyword and vector rankings (each `CANDIDATES` long), best first, each with its
    header ahead of its text and its fused score."""
    by_keyword = [iri for iri, _ in corpus.index.search(question, CANDIDATES)]
    by_vector = [row["iri"] for row in nearest_chunks(driver, vector, CANDIDATES)]
    fused = fuse([by_keyword, by_vector], k)
    return [{"iri": iri, "index": corpus.chunks[iri]["index"], "score": round(score, 6),
             "text": f"{corpus.chunks[iri]['header']}\n{corpus.chunks[iri]['text']}",
             "fields": corpus.chunks[iri]["fields"]}
            for iri, score in fused if iri in corpus.chunks]


def build_id(driver: Any) -> str:
    with driver.session() as session:
        rows = [dict(row) for row in session.run(BUILD, {"project": PROJECT})]
    return str(rows[0]["id"]) if rows else UNKNOWN


def _ledger_of(chunks: list[dict[str, Any]], question: str, build: str, ledger: EvidenceLedger,
               tool: str = "vector_search") -> EvidenceLedger:
    if ledger.build_id == UNKNOWN:
        ledger.build_id = build
    now = datetime.now(UTC).isoformat(timespec="seconds")
    for chunk in chunks:
        ledger.record({"tool": tool, "arguments": {"index": chunk["index"], "k": len(chunks)},
                       "build_id": build, "sources": [chunk["iri"]], "retrieved_at": now,
                       "values": {"iri": chunk["iri"], "index": chunk["index"], "score": chunk["score"],
                                  "text": chunk["text"], **chunk.get("fields", {})}})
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
    return await _answer(question, chunks, build, ledger, client, run_id, VERSION, "vector_search")


async def hybrid_answer(question: str, k: int = 8, *, client: Any = None, driver: Any = None,
                        embedder: Embedder | None = None, corpus: Corpus | None = None,
                        ledger: EvidenceLedger | None = None, run_id: str | None = None) -> Answer:
    """Answer `question` from the `k` chunks of the fused keyword and vector searches, with one model call. `corpus`
    is loaded from `driver` when not given (a run loads it once). Fails as `vector_answer` does."""
    if embedder is None:
        from phmsa_kg.embed import LocalEmbedder

        embedder = LocalEmbedder()
    if client is None:
        client = calls.make_async_client()
    if driver is None:
        import neo4j

        uri, user, password = config.neo4j_settings()
        with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as opened:
            return await hybrid_answer(question, k, client=client, driver=opened, embedder=embedder, corpus=corpus,
                                       ledger=ledger, run_id=run_id)
    corpus = corpus or Corpus.load(driver)
    ledger = ledger if ledger is not None else EvidenceLedger()
    build = build_id(driver)
    chunks = hybrid_chunks(driver, corpus, question, embedder.embed([question])[0], k)
    return await _answer(question, chunks, build, ledger, client, run_id, HYBRID_VERSION, "hybrid_search")


async def _answer(question: str, chunks: list[dict[str, Any]], build: str, ledger: EvidenceLedger, client: Any,
                  run_id: str | None, version: str, tool: str) -> Answer:
    """The one model call over the retrieved `chunks`, written into `ledger`, and the checked answer."""
    _ledger_of(chunks, question, build, ledger, tool)
    trace = Trace(run_id or new_run_id(), PURPOSE, build_id=build)
    content = (f"Question: {question}\n\nAs of: {AS_OF_LATEST.isoformat()}\n\nEvidence ledger (JSON):\n"
               + json.dumps([item.model_dump() for item in ledger.items]))
    try:
        response = await calls.acreate(
            client, purpose=PURPOSE, role="baseline", trace=trace, prompt_version=version, model=MODEL,
            max_tokens=MAX_TOKENS, system=[{"type": "text", "text": (PROMPTS / f"{version}.md").read_text(),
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
