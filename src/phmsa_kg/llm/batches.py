"""Message Batches at half price: cached IDs skipped, the guard run before every submission, a submitted batch's
worst case reserved in the usage log until its results are read, an uncollected batch resumed on a rerun, and only the
errored, expired and canceled IDs submitted again."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from phmsa_kg import config
from phmsa_kg.llm import calls, spend
from phmsa_kg.llm.cache import ResultCache, to_plain
from phmsa_kg.llm.trace import new_run_id

RESUBMISSIONS = 2
MAX_WAIT_SECONDS = 26 * 3600  # a batch ends within 24 hours; waiting longer means something is wrong


API_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")  # what the Message Batches API takes as a custom ID


def wire_id(key: str) -> str:
    """The custom ID sent for a request the caller keys `key`: the key itself when the API takes it, otherwise a
    stable digest of it (the extractors key requests by record IRI, longer than 64 characters and with slashes)."""
    return key if API_ID.fullmatch(key) else "r-" + hashlib.sha256(key.encode()).hexdigest()[:40]


class BatchTimeout(RuntimeError):
    """A batch didn't end within the wait. Its reservation and state stay, so a rerun collects it."""


def _state_path(custom_ids: list[str], prompt_version: str) -> Path:
    key = hashlib.sha256(json.dumps([sorted(custom_ids), prompt_version]).encode()).hexdigest()
    return config.cache_dir() / "batches" / f"{key}.json"


def _submit(client: Any, pending: dict[str, dict[str, Any]], *, purpose: str, run_id: str, state_path: Path) -> str:
    """Guard, reserve the worst case, submit and persist the batch's state. Returns the batch ID."""
    worst = sum(spend.estimate(spend.prompt_estimate(p), p.get("max_tokens", 0), p["model"], batch=True,
                               cache=spend.has_cache_control(p)) for p in pending.values())
    spend.guard(worst, purpose)
    reservation_id = spend.reserve(worst, purpose, run_id)
    try:
        batch = client.messages.batches.create(
            requests=[{"custom_id": wire_id(custom_id), "params": params} for custom_id, params in pending.items()])
    except BaseException:
        spend.release(reservation_id)
        raise
    state_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = state_path.with_name(f"{state_path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"batch_id": batch.id, "reservation_id": reservation_id,
                                     "custom_ids": sorted(pending)}))
    os.replace(temporary, state_path)
    return str(batch.id)


def run_batch(client: Any, requests: dict[str, dict[str, Any]], *, purpose: str, cache: ResultCache,
              prompt_version: str, poll_seconds: float = 60,
              max_wait_seconds: float = MAX_WAIT_SECONDS) -> dict[str, dict[str, Any]]:
    """Run `requests` (custom ID to `messages.create` parameters). Returns the successful results by custom ID, each
    as plain data. A refused or cut-off reply is logged and left out, and is not submitted again.

    A batch's worst case is reserved in the usage log before it is submitted and released once its results are
    recorded. Its state is kept under the cache directory, so a rerun after a crash collects the same batch."""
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
        state_path = _state_path(list(pending), prompt_version)
        if state_path.exists():
            state = json.loads(state_path.read_text())
            batch_id, reservation_id = state["batch_id"], state["reservation_id"]
        else:
            batch_id = _submit(client, pending, purpose=purpose, run_id=run_id, state_path=state_path)
            reservation_id = json.loads(state_path.read_text())["reservation_id"]
        waited_from = time.monotonic()
        while client.messages.batches.retrieve(batch_id).processing_status != "ended":
            if time.monotonic() - waited_from >= max_wait_seconds:
                raise BatchTimeout(f"Batch {batch_id} hasn't ended after {max_wait_seconds:.0f} s. Its worst case "
                                   "stays reserved; run again to collect it.")
            time.sleep(poll_seconds)
        failed: dict[str, dict[str, Any]] = {}
        by_wire = {wire_id(key): key for key in pending}
        for entry in client.messages.batches.results(batch_id):  # in any order: key by custom_id
            key, result = by_wire.get(entry.custom_id), entry.result
            if key is None:
                continue
            custom_id = key
            if result.type in ("errored", "expired", "canceled"):
                failed[custom_id] = pending[custom_id]
            elif result.type == "succeeded":
                message = result.message
                spend.record(message.usage, model=pending[custom_id]["model"], purpose=purpose, run_id=run_id,
                             batch=True)
                if message.stop_reason == "refusal":
                    calls.log_refusal(pending[custom_id], purpose, custom_id, run_id)
                elif message.stop_reason == "max_tokens":
                    calls.review_entry("truncations.jsonl", request_hash=calls.request_hash(pending[custom_id]),
                                       purpose=purpose, custom_id=custom_id, run_id=run_id)
                else:
                    plain = {**to_plain(message), "batch_run": run_id}  # which batch run read it, for provenance
                    cache.put(cache.key_for(pending[custom_id], prompt_version), plain)
                    results[custom_id] = plain
        spend.release(reservation_id)
        state_path.unlink(missing_ok=True)
        if resubmitted >= RESUBMISSIONS:
            break
        resubmitted += 1
        pending = failed
    return results
