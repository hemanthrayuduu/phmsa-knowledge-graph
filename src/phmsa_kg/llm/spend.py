"""The spend guard: one usage log shared by every checkout, a stop for the whole project and a ceiling for each
purpose. Nothing is sent to the API without passing `guard`."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from phmsa_kg import config
from phmsa_kg.llm import pricing

USAGE_LOG = config.cache_dir() / "llm-usage.jsonl"
STOP_AT = 25.0  # dollars: nothing is sent once the log shows this much, so the $30 budget keeps a margin
CEILINGS: dict[str, float] = {  # dollars, by purpose (the plan's budget table)
    "smoke": 0.50, "narrative-pilot": 0.25, "narrative-all": 3.00, "order-outcomes": 0.25,
    "investigation": 4.00, "judge": 0.50, "qa": 6.00,
    "visitors": 10.00,  # questions asked on a public copy, which also has its own limits (`agents.allowance`)
}
CHARS_PER_TOKEN = 3  # a pessimistic count, so an estimate runs high

_PURPOSE_AS: ContextVar[str | None] = ContextVar("purpose_as", default=None)


@contextmanager
def purpose_as(purpose: str) -> Iterator[None]:
    """Count every call made inside the block, in this task and the tasks it starts, under `purpose` whatever purpose
    the code that makes it names: the agents say `investigation`, and test 6 counts their runs under `qa`."""
    token = _PURPOSE_AS.set(purpose)
    try:
        yield
    finally:
        _PURPOSE_AS.reset(token)


@dataclass
class Tab:
    """What the calls made inside a `tab` block cost, and the most they may."""

    limit: float
    spent: float = 0.0


_TAB: ContextVar[Tab | None] = ContextVar("tab", default=None)


@contextmanager
def tab(limit: float = float("inf")) -> Iterator[Tab]:
    """Add up every call made inside the block, in this task and the tasks it starts. `guard` refuses the call that
    could pass `limit` dollars."""
    opened = Tab(limit)
    token = _TAB.set(opened)
    try:
        yield opened
    finally:
        _TAB.reset(token)


def _counted_as(purpose: str) -> str:
    return _PURPOSE_AS.get() or purpose


class BudgetExceeded(RuntimeError):
    """The logged spend plus a call's estimate would reach the stop or pass a purpose's ceiling."""


class UnknownPurpose(ValueError):
    """A call named a purpose that has no ceiling."""


def read_log(path: Path) -> list[dict[str, Any]]:
    """Every line of a usage log. An unreadable line raises BudgetExceeded: skipping it would under-count."""
    if not path.exists():
        return []
    entries = []
    for number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
            if not isinstance(entry, dict) or (entry.get("kind") != "release" and "cost" not in entry):
                raise ValueError
            if entry.get("kind") != "release":
                float(entry["cost"])
        except (ValueError, TypeError):
            raise BudgetExceeded(f"usage log line {number} is unreadable; repair it before spending more") from None
        entries.append(entry)
    return entries


def _entries() -> list[dict[str, Any]]:
    return read_log(USAGE_LOG)


def counted(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The entries that count as spent: calls, and reservations that have no release yet."""
    released = {entry.get("reservation_id") for entry in entries if entry.get("kind") == "release"}
    return [entry for entry in entries if entry.get("kind") != "release"
            and not (entry.get("kind") == "reservation" and entry.get("reservation_id") in released)]


def spent(purpose: str | None = None) -> float:
    """Dollars logged so far, for one purpose or for all, with every unreleased reservation counted at its worst
    case."""
    return sum(entry["cost"] for entry in counted(_entries()) if purpose is None or entry.get("purpose") == purpose)


def _append(entry: dict[str, Any]) -> None:
    USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with USAGE_LOG.open("a") as log:
        log.write(json.dumps(entry) + "\n")


def reserve(cost: float, purpose: str, run_id: str) -> str:
    """Log a worst-case cost before it can be incurred. Returns the reservation ID."""
    reservation_id = uuid.uuid4().hex
    _append({"at": datetime.now(UTC).isoformat(timespec="seconds"), "kind": "reservation", "run_id": run_id,
             "purpose": _counted_as(purpose), "reservation_id": reservation_id, "cost": cost})
    return reservation_id


def release(reservation_id: str) -> None:
    """End a reservation: the actual costs are logged, or nothing was spent."""
    _append({"at": datetime.now(UTC).isoformat(timespec="seconds"), "kind": "release",
             "reservation_id": reservation_id})


def record(usage: Any, *, model: str, purpose: str, run_id: str, batch: bool = False) -> float:
    """Append one response's four token counts and its cost to the usage log. Returns the cost in dollars."""
    cost = pricing.cost(model, usage, batch=batch)
    entry = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "run_id": run_id, "model": model,
             "purpose": _counted_as(purpose), "batch": batch,
             "input_tokens": getattr(usage, "input_tokens", None) or 0,
             "output_tokens": getattr(usage, "output_tokens", None) or 0,
             "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", None) or 0,
             "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", None) or 0,
             "cost": cost}
    _append(entry)
    one = _TAB.get()
    if one is not None:
        one.spent += cost
    return cost


def estimate(prompt_tokens: int, max_tokens: int, model: str, batch: bool = False, cache: bool = False) -> float:
    """The worst case for one request: the whole prompt at the input price (the cache-write price when the request
    carries `cache_control`) and every output token used. A prompt within 20% of the long-prompt limit is priced
    at the long tier, since the count is only an estimate."""
    tier = prompt_tokens if prompt_tokens <= 0.8 * pricing.LONG_PROMPT else pricing.LONG_PROMPT + 1
    price = pricing.price_for(model, tier)
    total = (prompt_tokens * (price.cache_write if cache else price.input) + max_tokens * price.output) / 1_000_000
    return total * pricing.BATCH if batch else total


def prompt_estimate(params: dict[str, Any]) -> int:
    """Prompt tokens of a request's parameters, counted from their length."""
    size = sum(len(json.dumps(params[key], default=str)) for key in ("system", "messages", "tools") if key in params)
    return size // CHARS_PER_TOKEN + 1


def has_cache_control(params: dict[str, Any]) -> bool:
    return "cache_control" in json.dumps({key: params[key] for key in ("system", "messages", "tools") if key in params},
                                         default=str)


def guard(estimate: float, purpose: str) -> None:
    """Raise BudgetExceeded when the spend plus this estimate reaches the stop or passes the purpose's ceiling."""
    purpose = _counted_as(purpose)
    if purpose not in CEILINGS:
        raise UnknownPurpose(f"{purpose!r} has no ceiling: add it to phmsa_kg.llm.spend.CEILINGS")
    one = _TAB.get()
    if one is not None and one.spent + estimate > one.limit:
        raise BudgetExceeded(f"This question has cost ${one.spent:.2f} and the next call could cost ${estimate:.2f} "
                             f"more, which passes its ${one.limit:.2f} limit. Nothing more was sent.")
    total = spent()
    if total + estimate >= STOP_AT:
        raise BudgetExceeded(f"The usage log {USAGE_LOG} shows ${total:.2f} spent and this call could cost "
                             f"${estimate:.2f} more, which reaches the ${STOP_AT:.0f} stop (the LLM budget is $30). "
                             "Nothing was sent.")
    by_purpose = spent(purpose)
    if by_purpose + estimate > CEILINGS[purpose]:
        raise BudgetExceeded(f"The {purpose} purpose has spent ${by_purpose:.2f} and this call could cost "
                             f"${estimate:.2f} more, which passes its ${CEILINGS[purpose]:.2f} ceiling. "
                             "Nothing was sent.")
