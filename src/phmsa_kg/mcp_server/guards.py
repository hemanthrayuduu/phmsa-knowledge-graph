"""The limits every tool keeps, and what keeps a secret out of an error."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote, quote_plus

from phmsa_kg import config

TIMEOUT = 10  # seconds a read transaction may run
RETRY_TIME = 0.5  # seconds the driver may spend retrying a transient failure: a timed-out read is not retried
MAX_ROWS = 50
MAX_SOURCES = 20
MAX_RESULT_BYTES = 20_000  # also keeps an investigation's context under the 100,000-token long-prompt price
SECRET_NAMES = ("NEO4J_PASSWORD", "GRAPHDB_ADMIN_PASSWORD", "GRAPHDB_READER_PASSWORD", "ANTHROPIC_API_KEY")  # for tests
REMOVED = "[removed]"


def configured_secrets() -> set[str]:
    """Every configured secret, from the environment or `.env` as the project's own config reads them."""
    _, admin, reader = config.graphdb_settings()
    values = {config.neo4j_settings()[2], admin, reader, config.anthropic_key() or ""}
    return {form for value in values if value for form in (value, quote(value, safe=""), quote(value), quote_plus(value))}


def scrub_secrets(text: str) -> str:
    """`text` without the passwords and the API key (also URL-encoded), whether the environment or `.env` holds them."""
    for value in sorted(configured_secrets(), key=len, reverse=True):  # the longest first, so none is left in part
        text = text.replace(value, REMOVED)
    return text


def fit(values: dict[str, Any], size) -> dict[str, Any]:
    """`values` cut to the byte limit. `size(values)` is the size of the whole result with those values. A list too
    long for the limit keeps its first rows (the longest list is cut first), and `truncated` says that rows are gone."""
    if size(values) <= MAX_RESULT_BYTES:
        return values
    cut = {**values, "truncated": True}
    while size(cut) > MAX_RESULT_BYTES:
        lists = [key for key, value in cut.items() if isinstance(value, list) and value]
        if not lists:  # nothing left to cut: the result keeps only that it was cut
            return {"truncated": True}
        longest = max(lists, key=lambda key: len(cut[key]))
        cut[longest] = cut[longest][: len(cut[longest]) // 2]
    return cut
