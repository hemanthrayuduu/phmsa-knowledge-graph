"""Keyword search for the hybrid baseline of test 6: Okapi BM25 over the chunks, in memory.

Words are lowercased runs of letters and digits, kept whole across inner dots and hyphens, so a section number
(195.452), a date (2015-03-10) and a report number (20150128) are each one word. A few common English words are left
out. The index is built once for a run, from the chunks and their headers.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable

WORD = re.compile(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*")
STOPWORDS = frozenset({"a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does", "for", "from", "had",
    "has", "have", "in", "is", "it", "its", "of", "on", "or", "than", "that", "the", "their", "them", "they", "this",
    "to", "was", "were", "what", "when", "where", "which", "who", "whose", "why", "with", "how", "many", "much"})
K1, B = 1.5, 0.75  # the usual Okapi BM25 settings


def words(text: str) -> list[str]:
    return [word for word in WORD.findall(text.lower()) if word not in STOPWORDS]


class BM25:
    """Okapi BM25 over documents given as (key, text)."""

    def __init__(self, documents: Iterable[tuple[str, str]]) -> None:
        self.keys: list[str] = []
        self.lengths: list[int] = []
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)  # word: (document, count)
        for key, text in documents:
            counts = Counter(words(text))
            number = len(self.keys)
            self.keys.append(key)
            self.lengths.append(sum(counts.values()))
            for word, count in counts.items():
                self.postings[word].append((number, count))
        self.average = sum(self.lengths) / len(self.lengths) if self.lengths else 0.0

    def idf(self, word: str) -> float:
        having = len(self.postings.get(word, ()))
        return math.log(1 + (len(self.keys) - having + 0.5) / (having + 0.5))

    def search(self, query: str, k: int) -> list[tuple[str, float]]:
        """The `k` best documents for `query`, best first (equal scores by key); none when no word matches."""
        scores: dict[int, float] = defaultdict(float)
        for word in dict.fromkeys(words(query)):
            weight = self.idf(word)
            for number, count in self.postings.get(word, ()):
                norm = K1 * (1 - B + B * self.lengths[number] / self.average)
                scores[number] += weight * count * (K1 + 1) / (count + norm)
        ranked = sorted(scores.items(), key=lambda item: (-item[1], self.keys[item[0]]))
        return [(self.keys[number], score) for number, score in ranked[:k]]


def fuse(rankings: Iterable[list[str]], k: int, constant: int = 60) -> list[tuple[str, float]]:
    """Reciprocal rank fusion: each key scores the sum of 1 / (constant + rank) over the rankings it is in (rank 1 is
    the best). The `k` best keys, best first (equal scores by key)."""
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, key in enumerate(ranking, 1):
            scores[key] += 1 / (constant + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:k]
