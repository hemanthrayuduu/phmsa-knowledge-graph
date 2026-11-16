"""Where a quote stands in a text. One rule for the orders, the narratives and the judge: a quote counts only when it
is in the text, apart from case and runs of whitespace, and doesn't run across a scrubbed name."""

from __future__ import annotations

import re
from dataclasses import dataclass

NAME = "[NAME]"
MARKERS = (NAME, "[email removed]", "[phone removed]")  # what the scrub leaves in place of what it removed
_MARKER = re.compile("|".join(re.escape(marker) for marker in MARKERS))


@dataclass(frozen=True)
class Span:
    """The first place a quote stands (`start` to `end` in the text) and how many places it stands."""

    start: int
    end: int
    count: int


def locate(quote: str, text: str) -> Span | None:
    """The first occurrence of `quote` in `text`, ignoring case and runs of whitespace, and how many there are
    (occurrences may overlap). None when it isn't there, or when every place it stands overlaps a scrub marker: a
    quote that would run across a `[NAME]` token is refused, whether it covers the token or only part of it."""
    words = quote.split()
    if not words:
        return None
    pattern = re.compile(r"(?=(" + r"\s+".join(re.escape(word) for word in words) + "))", re.IGNORECASE)
    markers = [(found.start(), found.end()) for found in _MARKER.finditer(text)]
    places = [(found.start(1), found.end(1)) for found in pattern.finditer(text)]
    clean = [(start, end) for start, end in places
             if not any(start < stop and end > begin for begin, stop in markers)]
    return Span(clean[0][0], clean[0][1], len(clean)) if clean else None
