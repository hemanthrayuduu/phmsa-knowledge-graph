"""Prices in dollars per million tokens, and what a response's usage costs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

LONG_PROMPT = 100_000  # a prompt of more prompt tokens than this is priced at the long-prompt rate
BATCH = 0.5  # the Message Batches discount


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_write: float  # 5-minute cache writes, 1.25 times the input price
    cache_read: float  # 0.1 times the input price


@dataclass(frozen=True)
class ModelPrices:
    short: Price  # up to LONG_PROMPT prompt tokens
    long: Price  # above it


# checked 2026-11-15 against the Claude API reference (cached 2026-11-03)
PRICES: dict[str, ModelPrices] = {
    "claude-haiku-5-5": ModelPrices(short=Price(0.10, 0.50, 0.125, 0.01), long=Price(0.50, 2.50, 0.625, 0.05)),
}


class UnknownModel(ValueError):
    """A model that has no entry in PRICES."""


def _count(usage: Any, name: str) -> int:
    return getattr(usage, name, None) or 0


def prompt_tokens(usage: Any) -> int:
    return (_count(usage, "input_tokens") + _count(usage, "cache_creation_input_tokens")
            + _count(usage, "cache_read_input_tokens"))


def price_for(model: str, prompt: int) -> Price:
    try:
        prices = PRICES[model]
    except KeyError:
        raise UnknownModel(f"No prices for model {model!r}: add them to phmsa_kg.llm.pricing.PRICES") from None
    return prices.long if prompt > LONG_PROMPT else prices.short


def cost(model: str, usage: Any, batch: bool = False) -> float:
    """Dollars for one response: cache writes and reads at their own rates, the long-prompt rate when the prompt
    (input plus cache writes plus cache reads) is over LONG_PROMPT, and half price for a batch."""
    price = price_for(model, prompt_tokens(usage))
    total = (_count(usage, "input_tokens") * price.input
             + _count(usage, "cache_creation_input_tokens") * price.cache_write
             + _count(usage, "cache_read_input_tokens") * price.cache_read
             + _count(usage, "output_tokens") * price.output) / 1_000_000
    return total * BATCH if batch else total
