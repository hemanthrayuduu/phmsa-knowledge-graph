"""The spend guard: one usage log shared by every checkout, a stop for the whole project and a ceiling for each
purpose. Nothing is sent to the API without passing `guard`."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from phmsa_kg import config
from phmsa_kg.llm import pricing

USAGE_LOG = config.cache_dir() / "llm-usage.jsonl"
STOP_AT = 25.0  # dollars: nothing is sent once the log shows this much, so the $30 budget keeps a margin
CEILINGS: dict[str, float] = {  # dollars, by purpose (the plan's budget table)
    "smoke": 0.50, "narrative-pilot": 0.25, "narrative-all": 3.00, "order-outcomes": 0.25,
    "investigation": 4.00, "judge": 0.50, "qa": 6.00,
}
CHARS_PER_TOKEN = 3  # a pessimistic count, so an estimate runs high


class BudgetExceeded(RuntimeError):
    """The logged spend plus a call's estimate would reach the stop or pass a purpose's ceiling."""


class UnknownPurpose(ValueError):
    """A call named a purpose that has no ceiling."""


def _entries() -> list[dict[str, Any]]:
    if not USAGE_LOG.exists():
        return []
    return [json.loads(line) for line in USAGE_LOG.read_text().splitlines() if line.strip()]


def spent(purpose: str | None = None) -> float:
    """Dollars logged so far, for one purpose or for all."""
    return sum(entry["cost"] for entry in _entries() if purpose is None or entry.get("purpose") == purpose)


def record(usage: Any, *, model: str, purpose: str, run_id: str, batch: bool = False) -> float:
    """Append one response's four token counts and its cost to the usage log. Returns the cost in dollars."""
    cost = pricing.cost(model, usage, batch=batch)
    entry = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "run_id": run_id, "model": model,
             "purpose": purpose, "batch": batch,
             "input_tokens": getattr(usage, "input_tokens", None) or 0,
             "output_tokens": getattr(usage, "output_tokens", None) or 0,
             "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", None) or 0,
             "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", None) or 0,
             "cost": cost}
    USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with USAGE_LOG.open("a") as log:
        log.write(json.dumps(entry) + "\n")
    return cost


def estimate(prompt_tokens: int, max_tokens: int, model: str, batch: bool = False) -> float:
    """The worst case for one request: the whole prompt at the input price and every output token used."""
    price = pricing.price_for(model, prompt_tokens)
    total = (prompt_tokens * price.input + max_tokens * price.output) / 1_000_000
    return total * pricing.BATCH if batch else total


def prompt_estimate(params: dict[str, Any]) -> int:
    """Prompt tokens of a request's parameters, counted from their length."""
    size = sum(len(json.dumps(params[key], default=str)) for key in ("system", "messages", "tools") if key in params)
    return size // CHARS_PER_TOKEN + 1


def guard(estimate: float, purpose: str) -> None:
    """Raise BudgetExceeded when the spend plus this estimate reaches the stop or passes the purpose's ceiling."""
    if purpose not in CEILINGS:
        raise UnknownPurpose(f"{purpose!r} has no ceiling: add it to phmsa_kg.llm.spend.CEILINGS")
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
