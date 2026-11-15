"""Chunks of text for retrieval: incident narratives and rule paragraphs. Most narratives are one chunk."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from phmsa_kg.facts.models import FactSet

MAX_WORDS = 350
MIN_UNCOVERED_WORDS = 15
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Chunk:
    iri: str
    parent_iri: str  # a narrative's incident; a rule chunk's paragraph, or its section when it has no paragraphs
    kind: Literal["narrative", "rule"]
    n: int
    text: str


def split_text(text: str, max_words: int = MAX_WORDS) -> list[str]:
    """The text whole when it fits, otherwise packed sentence by sentence into pieces of at most `max_words` words.
    A sentence longer than that is cut by words. Joining the pieces with a space gives the text back."""
    text = text.strip()
    if len(text.split()) <= max_words:
        return [text] if text else []
    pieces: list[list[str]] = []
    for sentence in _SENTENCE_END.split(text):
        words = sentence.split()
        if pieces and len(pieces[-1]) + len(words) <= max_words:
            pieces[-1] += words
            continue
        for start in range(0, len(words), max_words):
            pieces.append(words[start:start + max_words])
    return [" ".join(words) for words in pieces]


def narrative_chunks(incident_iri: str, text: str, max_words: int = MAX_WORDS) -> list[Chunk]:
    return [Chunk(f"{incident_iri}/narrative/{n}", incident_iri, "narrative", n, piece)
            for n, piece in enumerate(split_text(text, max_words))]


def _uncovered(section_text: str, paragraph_texts: list[str]) -> str:
    """The section text with each paragraph's text taken out (first occurrence, in order), whitespace collapsed."""
    rest = section_text
    for text in paragraph_texts:
        if text.strip():
            rest = rest.replace(text.strip(), " ", 1)
    return " ".join(rest.split())


def rule_chunks(facts: FactSet, max_words: int = MAX_WORDS) -> list[Chunk]:
    """One chunk per paragraph, and per section for its text no paragraph covers (lead-ins, tables, notes) when that
    is at least 15 words, or all of it when the section has no paragraphs. Stubs and blank texts get none."""
    chunks: list[Chunk] = []
    for section in facts.sections:
        if section.stub:
            continue
        sources = [(p.iri, p.text) for p in section.paragraphs]
        if not sources:
            sources = [(section.iri, section.text or "")]
        else:
            rest = _uncovered(section.text or "", [p.text for p in section.paragraphs])
            if len(rest.split()) >= MIN_UNCOVERED_WORDS:
                sources.append((section.iri, rest))
        for iri, text in sources:
            chunks += [Chunk(f"{iri}/chunk/{n}", iri, "rule", n, piece)
                       for n, piece in enumerate(split_text(text, max_words))]
    return chunks
