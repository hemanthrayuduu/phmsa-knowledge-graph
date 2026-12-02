"""Final-order outcomes read by a model, and every answer checked in code (spec 5.3.1).

One request per order: a fixed instruction block, cached, then the case's alleged violations and the order's text.
One Message Batches job for the sample, under the purpose `order-outcomes`, with every result cached. An outcome the
case doesn't list, a second outcome for a violation, or a quote that isn't in the text (by `quotes.locate`) is dropped
and logged, with counts and IRIs only. The model's readings are scored in test 5 and never enter the graph: the
graph's outcomes come from the maintainer's hand labels (Decision 4).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from phmsa_kg.extract import quotes
from phmsa_kg.extract.schemas import OrderOutcomes, Outcome, output_schema
from phmsa_kg.facts.models import AllegedViolation
from phmsa_kg.llm import batches, calls
from phmsa_kg.llm.cache import ResultCache
from phmsa_kg.snapshot.scrub import find_names

MODEL = "claude-haiku-5-5"
PURPOSE = "order-outcomes"
VERSION = "order-outcomes-v1"  # the prompt's file name, and its version in every cache key
# Prompts tried and not adopted, whose cached readings test 5 also scores. They were written after reading v1's errors
# against the hand labels, so their scores on those labels are optimistic; neither beat v1 even so.
TRIED_VERSIONS = ("order-outcomes-v2", "order-outcomes-v3")
EFFORT = "low"
MAX_TOKENS = 2000  # about 400 are used: one outcome and a quote for each alleged violation
CACHE_NAME = "order-outcomes"
PROMPTS = Path(__file__).parent / "prompts"

UNKNOWN_VIOLATION = "an outcome for a violation the case doesn't list"
REPEATED = "more than one outcome for the violation"
NOT_IN_TEXT = "a quote that is not in the text"


@dataclass(frozen=True)
class Dropped:
    alleged_violation: str
    reason: str


@dataclass
class Extraction:
    kept: dict[str, list[Outcome]] = field(default_factory=dict)  # by case IRI
    dropped: dict[str, list[Dropped]] = field(default_factory=dict)  # only the cases that lost an outcome
    missing: list[str] = field(default_factory=list)  # cases with no text, or no usable reply
    name_candidates: int = 0  # kept quotes holding an honorific and a name, counted for the privacy pass
    quotes_checked: int = 0  # every outcome the model gave for a listed violation


def load_prompt(version: str = VERSION) -> str:
    return (PROMPTS / f"{version}.md").read_text()


def order_request(case: str, text: str, violations: Sequence[AllegedViolation], prompt: str) -> dict[str, Any]:
    """The batch request for one order: `custom_id` is the case IRI; the system prompt is cached; the user message
    lists the alleged violations (IRIs and citations as written), then the order's text."""
    listing = "\n".join(f"- {violation.iri} | cited as written: {violation.citation}" for violation in violations)
    content = f"Case: {case}\n\nAlleged violations:\n{listing}\n\nText of the order:\n{text}"
    return {"custom_id": case, "params": {
        "model": MODEL, "max_tokens": MAX_TOKENS, "thinking": {"type": "disabled"},
        "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": output_schema()}},
        "system": [{"type": "text", "text": prompt, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": content}]}}


def parse_reply(result: Any) -> OrderOutcomes | None:
    """The reply as `OrderOutcomes`: given as one, or as a message's plain data. None when it doesn't fit."""
    if isinstance(result, OrderOutcomes):
        return result
    try:
        blocks = result["content"] if isinstance(result, dict) else result.content
        text = "".join(b["text"] if isinstance(b, dict) else b.text for b in blocks
                       if (b["type"] if isinstance(b, dict) else b.type) == "text")
        return OrderOutcomes.model_validate_json(text)
    except (KeyError, AttributeError, TypeError, ValidationError):
        return None



def privacy_records(texts: Mapping[str, str]) -> list[tuple[str, str, str]]:
    """`(source, key, text)` for the count-only privacy check, as the scrub's own review lists them: each order under
    its file in raw/, keyed by its case number."""
    from phmsa_kg.snapshot.scrub import ORDERS

    return [(f"{ORDERS}/{cpf}.txt", cpf, text) for cpf, text in texts.items()]

def name_candidates(kept: Sequence[Outcome]) -> int:
    """How many kept quotes the scrub's name finder flags. A count only: the match is never returned."""
    return sum(len(find_names([("quote", "outcome", outcome.quote)])) > 0 for outcome in kept)


def check_outcomes(result: Any, text: str, violations: Sequence[AllegedViolation],
                   case: str | None = None) -> tuple[list[Outcome], list[Dropped]]:
    """Keep the outcomes that are for a listed violation, once each, with a quote `quotes.locate` finds in `text`.
    The rest are dropped and logged to `order-outcome-drops.jsonl` (IRIs and reasons, never a quote). A reply that
    doesn't fit the schema gives nothing. Each kept quote goes through the scrub's name finder, and the count is
    logged to `order-outcome-checks.jsonl` for the privacy pass."""
    reply = parse_reply(result)
    if reply is None:
        return [], []
    listed = {violation.iri for violation in violations}
    kept: list[Outcome] = []
    dropped: list[Dropped] = []
    repeats = 0
    for outcome in reply.outcomes:
        reason = None
        if outcome.alleged_violation not in listed:
            reason = UNKNOWN_VIOLATION
        elif any(done.alleged_violation == outcome.alleged_violation for done in kept):
            reason = REPEATED
        else:
            found = quotes.locate(outcome.quote, text)
            if found is None:
                reason = NOT_IN_TEXT
            elif found.count > 1:
                repeats += 1  # kept: the words are in the order, but where is ambiguous
        if reason:
            dropped.append(Dropped(outcome.alleged_violation, reason))
            calls.review_entry("order-outcome-drops.jsonl", case=case or "unknown",
                               alleged_violation=outcome.alleged_violation, reason=reason)
        else:
            kept.append(outcome)
    calls.review_entry("order-outcome-checks.jsonl", case=case or "unknown", kept=len(kept), dropped=len(dropped),
                       quotes_that_repeat=repeats, name_candidates=name_candidates(kept))
    return kept, dropped


def requests_for(cases: Sequence[Any], texts: dict[str, str], prompt: str) -> dict[str, dict[str, Any]]:
    """The requests of the cases that have an order text and an alleged violation, by case IRI."""
    requests = (order_request(case.iri, texts[case.cpf], case.violations, prompt)
                for case in cases if case.cpf in texts and case.violations)
    return {request["custom_id"]: request["params"] for request in requests}


def _collect(cases: Sequence[Any], texts: dict[str, str], results: dict[str, dict[str, Any]]) -> Extraction:
    run = Extraction()
    for case in cases:
        if not case.violations:
            continue
        reply = parse_reply(results.get(case.iri)) if case.cpf in texts and case.iri in results else None
        if reply is None:
            run.missing.append(case.iri)
            continue
        kept, dropped = check_outcomes(reply, texts[case.cpf], case.violations, case.iri)
        run.kept[case.iri] = kept
        run.quotes_checked += len(kept) + sum(d.reason != UNKNOWN_VIOLATION for d in dropped)
        run.name_candidates += name_candidates(kept)
        if dropped:
            run.dropped[case.iri] = dropped
    return run


def extract(client: Any, cases: Sequence[Any], texts: dict[str, str], *, poll_seconds: float = 60) -> Extraction:
    """Run one batch for the orders (cached results are not sent again) and check every reply."""
    requests = requests_for(cases, texts, load_prompt())
    results = batches.run_batch(client, requests, purpose=PURPOSE, cache=ResultCache(CACHE_NAME),
                                prompt_version=VERSION, poll_seconds=poll_seconds) if requests else {}
    return _collect(cases, texts, results)


def cached_readings(cases: Sequence[Any], texts: dict[str, str], version: str = VERSION) -> Extraction:
    """The orders' readings under the prompt `version`, from the result cache alone, for test 5: no client, and no
    cost."""
    cache = ResultCache(CACHE_NAME)
    requests = requests_for(cases, texts, load_prompt(version))
    results = {iri: hit for iri, params in requests.items()
               if (hit := cache.get(cache.key_for(params, version))) is not None}
    return _collect(cases, texts, results)
