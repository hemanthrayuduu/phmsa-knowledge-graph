"""One node per operator, named from its latest filing, with the other names it has filed under kept as aliases."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from phmsa_kg.facts.models import Operator
from phmsa_kg.ids import operator_iri

Observation = tuple[int, date, str | None]  # a name a filing gives an operator: (operator ID, the filing's date, name)


def _key(name: str) -> str:
    """What two spellings of a name are compared by: case and whitespace don't matter."""
    return "".join(name.split()).casefold()


def collect_operators(observations: Iterable[Observation], referenced: Iterable[int]) -> list[Operator]:
    """One operator for every referenced ID, in ID order. The date of an observation is an incident's date, a case's
    opened date, or December 31 of an annual report's year, and its name is as written.

    An operator's name is the latest dated observation's. Its aliases are every other distinct name, compared ignoring
    case and whitespace, written as last used, and sorted. A blank name is no name, an operator that no filing names
    has none, and an ID that nothing references gets no operator. Two names on the same day are ordered by the names
    themselves, so the result never depends on the order of the observations."""
    seen: dict[int, list[tuple[date, str]]] = {}
    for operator_id, when, name in observations:
        text = (name or "").strip()
        if text:
            seen.setdefault(operator_id, []).append((when, text))
    operators = []
    for operator_id in sorted(set(referenced)):
        filings = sorted(seen.get(operator_id, []))  # oldest first, so a spelling used again is the later one
        spellings = {_key(text): text for _, text in filings}
        name = filings[-1][1] if filings else None
        if name is not None:
            del spellings[_key(name)]
        operators.append(Operator(iri=operator_iri(operator_id), operator_id=operator_id, name=name,
                                  aliases=sorted(spellings.values())))
    return operators
