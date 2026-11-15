"""Message Batches at half price: cached IDs skipped, the guard run before every submission, and only the errored
and expired IDs submitted again."""

from __future__ import annotations

import time
from typing import Any

from phmsa_kg.llm import calls, spend
from phmsa_kg.llm.cache import ResultCache, to_plain
from phmsa_kg.llm.trace import new_run_id

RESUBMISSIONS = 2


def run_batch(client: Any, requests: dict[str, dict[str, Any]], *, purpose: str, cache: ResultCache,
              prompt_version: str, poll_seconds: float = 60) -> dict[str, dict[str, Any]]:
    """Run `requests` (custom ID to `messages.create` parameters). Returns the successful results by custom ID, each
    as plain data. A refused or cut-off reply is logged and left out, and is not submitted again."""
    run_id = new_run_id()
    results: dict[str, dict[str, Any]] = {}
    pending: dict[str, dict[str, Any]] = {}
    for custom_id, params in requests.items():
        hit = cache.get(cache.key_for(params, prompt_version))
        if hit is None:
            calls.refuse_forbidden(params)
            pending[custom_id] = params
        else:
            results[custom_id] = hit
    resubmitted = 0
    while pending:
        worst = sum(spend.estimate(spend.prompt_estimate(p), p.get("max_tokens", 0), p["model"], batch=True)
                    for p in pending.values())
        spend.guard(worst, purpose)
        batch = client.messages.batches.create(
            requests=[{"custom_id": custom_id, "params": params} for custom_id, params in pending.items()])
        while client.messages.batches.retrieve(batch.id).processing_status != "ended":
            time.sleep(poll_seconds)
        failed: dict[str, dict[str, Any]] = {}
        for entry in client.messages.batches.results(batch.id):  # in any order: key by custom_id
            custom_id, result = entry.custom_id, entry.result
            if result.type in ("errored", "expired"):
                failed[custom_id] = pending[custom_id]
            elif result.type == "succeeded":
                message = result.message
                spend.record(message.usage, model=pending[custom_id]["model"], purpose=purpose, run_id=run_id,
                             batch=True)
                if message.stop_reason == "refusal":
                    calls.log_refusal(pending[custom_id], purpose, custom_id, run_id)
                elif message.stop_reason != "max_tokens":
                    plain = to_plain(message)
                    cache.put(cache.key_for(pending[custom_id], prompt_version), plain)
                    results[custom_id] = plain
        if resubmitted >= RESUBMISSIONS:
            break
        resubmitted += 1
        pending = failed
    return results
