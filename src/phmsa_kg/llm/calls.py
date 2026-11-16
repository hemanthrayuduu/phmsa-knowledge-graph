"""Every model call goes through here: forbidden parameters refused, the spend guard run first, usage recorded and
the step traced whatever the stop reason, and a refusal or a cut-off reply raised."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, datetime
from typing import Any

import anthropic
from pydantic import BaseModel, ValidationError

from phmsa_kg import config
from phmsa_kg.llm import spend
from phmsa_kg.llm.trace import Trace

FORBIDDEN = ("temperature", "top_p", "top_k")  # Haiku 5.5 answers a non-default value with a 400


class LLMFailure(RuntimeError):
    """A model call that ended without a usable answer."""


class Refused(LLMFailure):
    """The model refused. Haiku 5.5 has no server-side fallback, so this is the end of the line."""


class Truncated(LLMFailure):
    """The reply ran out of tokens."""


class SchemaMiss(LLMFailure):
    """The reply didn't fit its schema, even after one retry with the error."""


class ForbiddenParameter(ValueError):
    """A request Haiku 5.5 would answer with a 400, refused before it is sent."""


def make_client(max_retries: int = 2, api_key: str | None = None) -> Any:
    """The key from the environment or `.env` when there is one, else the SDK's own credential lookup."""
    key = api_key or config.anthropic_key()
    return (anthropic.Anthropic(api_key=key, max_retries=max_retries) if key
            else anthropic.Anthropic(max_retries=max_retries))


def make_async_client(max_retries: int = 2, api_key: str | None = None) -> Any:
    """`make_client` for the agents, which run on one event loop."""
    key = api_key or config.anthropic_key()
    return (anthropic.AsyncAnthropic(api_key=key, max_retries=max_retries) if key
            else anthropic.AsyncAnthropic(max_retries=max_retries))


def refuse_forbidden(params: dict[str, Any]) -> None:
    for name in FORBIDDEN:
        if name in params:
            raise ForbiddenParameter(f"{name} is refused: Haiku 5.5 answers a non-default value with a 400")
    if "budget_tokens" in (params.get("thinking") or {}):
        raise ForbiddenParameter("thinking.budget_tokens is refused: Haiku 5.5's thinking is adaptive")
    if (params.get("tool_choice") or {}).get("type") in ("tool", "any"):
        raise ForbiddenParameter("a forced tool choice is refused: use tool_choice auto")
    messages = params.get("messages") or []
    if messages and messages[-1].get("role") == "assistant":
        raise ForbiddenParameter("a last message from the assistant (prefill) is refused: Haiku 5.5 answers it "
                                 "with a 400")


def request_hash(params: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()


def review_entry(name: str, **fields: Any) -> None:
    """Append one line, counts and hashes only, to `review/NAME.jsonl` for the maintainer."""
    path = config.cache_dir() / "review" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as out:
        out.write(json.dumps({"at": datetime.now(UTC).isoformat(timespec="seconds"), **fields}) + "\n")


def log_refusal(params: dict[str, Any], purpose: str, custom_id: str | None, run_id: str) -> None:
    review_entry("refusals.jsonl", request_hash=request_hash(params), purpose=purpose, custom_id=custom_id,
                 run_id=run_id)


def account(message: Any, *, model: str, effort: str | None, purpose: str, role: str, trace: Trace,
            prompt_version: str, latency: float) -> float:
    """Record a response's usage and trace the step. Returns the cost."""
    cost = spend.record(message.usage, model=model, purpose=purpose, run_id=trace.run_id)
    trace.model_step(role=role, model=model, effort=effort, usage=message.usage, latency=latency,
                     prompt_version=prompt_version)
    return cost


def text_of(message: Any) -> str:
    return "".join(block.text for block in message.content if block.type == "text")


def _before(params: dict[str, Any], purpose: str) -> float:
    """Refuse what Haiku 5.5 would answer with a 400, and stop at the guard. Returns when the call starts."""
    refuse_forbidden(params)
    spend.guard(spend.estimate(spend.prompt_estimate(params), params.get("max_tokens", 0), params["model"],
                               cache=spend.has_cache_control(params)), purpose)
    return time.monotonic()


def _after(message: Any, started: float, params: dict[str, Any], *, purpose: str, role: str, trace: Trace,
           prompt_version: str, custom_id: str | None) -> Any:
    """Record what the call cost and trace it, then raise on a refusal or a cut-off reply."""
    account(message, model=params["model"], effort=(params.get("output_config") or {}).get("effort"),
            purpose=purpose, role=role, trace=trace, prompt_version=prompt_version,
            latency=time.monotonic() - started)
    if message.stop_reason == "refusal":
        log_refusal(params, purpose, custom_id, trace.run_id)
        raise Refused(f"The {role} call was refused (logged for review in {config.cache_dir() / 'review'}).")
    if message.stop_reason == "max_tokens":
        raise Truncated(f"The {role} reply ran out of tokens, so its answer can't be trusted.")
    return message


def create(client: Any, *, purpose: str, role: str, trace: Trace, prompt_version: str,
           custom_id: str | None = None, **params: Any) -> Any:
    """`messages.create` behind the guard. Raises Refused or Truncated after recording what the call cost."""
    started = _before(params, purpose)
    return _after(client.messages.create(**params), started, params, purpose=purpose, role=role, trace=trace,
                  prompt_version=prompt_version, custom_id=custom_id)


async def acreate(client: Any, *, purpose: str, role: str, trace: Trace, prompt_version: str,
                  custom_id: str | None = None, **params: Any) -> Any:
    """`create` on an async client."""
    started = _before(params, purpose)
    return _after(await client.messages.create(**params), started, params, purpose=purpose, role=role, trace=trace,
                  prompt_version=prompt_version, custom_id=custom_id)


def create_validated(client: Any, model_class: type[BaseModel], *, purpose: str, role: str, trace: Trace,
                     prompt_version: str, custom_id: str | None = None, **params: Any) -> BaseModel:
    """`create`, then validate the reply. A miss goes back to the model once with the error, then to review."""
    attempt = dict(params)
    for retry in (True, False):
        text = text_of(create(client, purpose=purpose, role=role, trace=trace, prompt_version=prompt_version,
                              custom_id=custom_id, **attempt))
        try:
            return model_class.model_validate_json(text)
        except ValidationError as invalid:
            if not retry:
                review_entry("schema-misses.jsonl", request_hash=request_hash(params), purpose=purpose,
                             custom_id=custom_id, run_id=trace.run_id, errors=invalid.error_count())
                raise SchemaMiss(f"The {role} reply doesn't fit its schema after a retry: {invalid}") from invalid
            attempt = {**params, "messages": [
                *params["messages"], {"role": "assistant", "content": text},
                {"role": "user", "content": f"That reply doesn't fit the schema: {invalid}\nReply again, fixing "
                                            "every error."}]}
    raise AssertionError("unreachable")
