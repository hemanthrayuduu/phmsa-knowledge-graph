"""The picture of an answer: the records its evidence cites, and how the graph links them.

It is drawn from the saved links, never by a model. `SHOWN` is the allow-list: a kind of record that isn't in it is
left out, and so is every property it doesn't name, so nothing new in the graph reaches the page until someone adds it
here. A narrative and an investigation are not in it. An alleged violation stands behind its case: the case is linked
to the rule section it alleges was broken.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from typing import Any

from phmsa_kg import config
from phmsa_kg.ids import section_iri
from phmsa_kg.mcp_server.graph_tools import GraphTools
from phmsa_kg.mcp_server.memory import links_of

QUESTION = "question"  # the ID and the kind of the one node that is no record
MAIN = 40  # the most records drawn at first; the page has a button for the rest
CASES, INCIDENTS, RULES = 3, 2, 3  # drawn at first for each unit of a large brief

# Each kind of record: what the page calls it, and the only properties read. Dates come as text.
SHOWN: dict[str, tuple[str, tuple[str, ...]]] = {
    "Operator": ("operator", ("operator_id", "name")),
    "RiskAssessment": ("risk", ("score", "rank", "sig_count", "miles", "state", "system", "as_of")),
    "Incident": ("incident", ("date", "state", "system", "report_number", "significant", "fatalities", "injuries",
                              "barrels", "material", "installation_year")),
    "EnforcementCase": ("case", ("cpf", "case_type", "opened", "status", "proposed_penalty", "assessed_penalty")),
    "Section": ("rule", ("number", "title", "subpart_title")),
    "Cause": ("cause", ("label",)),
    "Mileage": ("mileage", ("year", "state", "system", "onshore_miles")),
    "Community": ("group", ("size", "system", "top_causes")),
    "FinalOrder": ("order", ("cpf", "date", "doc_type")),
}
DATES = {"date", "opened", "as_of"}
SYSTEMS = {"hl": "hazardous liquid", "gt": "gas transmission"}

# How the page words each link, from its first record to its second.
LINKS = {"REPORTED_BY": "reported by", "AGAINST": "opened against", "ASSESSES": "rates", "NAMES": "names",
         "SIMILAR_TO": "has a record like", "REFERS_TO": "refers to", "HAS_CAUSE": "caused by",
         "BROADER": "is a kind of", "IN_UNIT": "happened on the pipe in", "FOR_OPERATOR": "counts the pipe of",
         "IN_COMMUNITY": "belongs to", "FINAL_ORDER_OF": "decides"}
ALLEGES = "alleges a violation of"

DIRECT = """
MATCH (a) WHERE a.iri IN $iris
MATCH (a)-[r]->(b) WHERE type(r) IN $types AND b.iri IN $iris
RETURN DISTINCT a.iri AS source, type(r) AS type, b.iri AS target
"""
ALLEGED = """
MATCH (c:EnforcementCase)-[:ALLEGES]->(:AllegedViolation)-[:CITES]->(s:Section)
WHERE c.iri IN $iris AND s.iri IN $iris
RETURN DISTINCT c.iri AS source, s.iri AS target
"""


def record_query(label: str) -> str:
    columns = ", ".join(f"toString(n.{name}) AS {name}" if name in DATES else f"n.{name} AS {name}"
                        for name in SHOWN[label][1])
    return f"MATCH (n:{label}) WHERE n.iri IN $iris RETURN n.iri AS iri, {columns}"


def cited_iris(result: dict[str, Any], ledger: list[dict[str, Any]]) -> list[str]:
    """The IRIs of the records behind a result: the sources of the evidence its claims cite, its operators, and the
    sections a brief names. An alleged violation gives its case."""
    operators, sources = links_of(result, ledger)
    sections = [section_iri(str(rule.get("section", "")).strip()) for unit in result.get("ranking") or []
                if isinstance(unit, dict) for rule in unit.get("rules_to_check") or [] if isinstance(rule, dict)]
    found = [iri.split("/violation/")[0] if iri.startswith(config.ID + "case/") else iri
             for iri in [*operators, *sources, *sections]]
    return list(dict.fromkeys(found))


def _number(value: Any) -> str:
    return f"{value:,.1f}".removesuffix(".0") if isinstance(value, float) else f"{value:,}"


def _month(day: Any) -> str:
    try:
        return f"{date.fromisoformat(str(day)):%b %Y}"
    except ValueError:
        return "Undated"


def _day(day: Any) -> str:
    try:
        parsed = date.fromisoformat(str(day))
    except ValueError:
        return "unknown"
    return f"{parsed.day} {parsed:%b %Y}"


def _words(text: Any) -> str:
    return " ".join(str(text or "").split())


def _sentence(text: Any) -> str:
    return _words(text).lower().capitalize()


def _title(kind: str, row: dict[str, Any]) -> str:
    if kind == "operator":
        return _words(row.get("name")) or f"Operator {row.get('operator_id')}"
    if kind == "risk":
        return f"Risk score {_number(float(row['score']))}" if row.get("score") is not None else "Risk score"
    if kind == "incident":
        return f"{_month(row.get('date'))} incident"
    if kind == "case":
        return f"Case {_words(row.get('cpf'))}"
    if kind == "rule":
        return f"Rule {_words(row.get('number'))}"
    if kind == "cause":
        return _sentence(row.get("label"))
    if kind == "mileage":
        return f"{row.get('year')} mileage"
    if kind == "group":
        return f"Group of {row.get('size')} operators"
    return "Final order"


def _facts(kind: str, row: dict[str, Any]) -> list[list[str]]:
    """What the page says about a record, in plain words: [name, value] pairs, without the ones that are missing."""
    system, state = SYSTEMS.get(str(row.get("system"))), row.get("state")
    where = ", ".join(str(part) for part in (state, system) if part)
    facts: list[tuple[str, Any]] = []
    if kind == "operator":
        facts = [("Operator ID", str(row.get("operator_id") or ""))]
    elif kind == "risk":
        facts = [("Where", where), ("Rank there", row.get("rank")), ("Significant incidents", row.get("sig_count")),
                 ("Miles of pipe", row.get("miles")), ("As of", _day(row.get("as_of")))]
    elif kind == "incident":
        facts = [("Date", _day(row.get("date"))), ("Where", where),
                 ("Significant", {True: "yes", False: "no"}.get(row.get("significant"))),  # type: ignore[arg-type]
                 ("Deaths", row.get("fatalities")), ("Injuries", row.get("injuries")),
                 ("Barrels spilled", row.get("barrels")), ("Pipe installed", str(row.get("installation_year") or "")),
                 ("Material", _sentence(row.get("material"))), ("Report number", str(row.get("report_number") or ""))]
    elif kind == "case":
        facts = [("Type", row.get("case_type")), ("Opened", _day(row.get("opened"))), ("Status", row.get("status")),
                 ("Proposed penalty", _dollars(row.get("proposed_penalty"))),
                 ("Assessed penalty", _dollars(row.get("assessed_penalty")))]
    elif kind == "rule":
        facts = [("Title", _words(row.get("title"))), ("Part of", _words(row.get("subpart_title")))]
    elif kind == "mileage":
        facts = [("Where", where), ("Onshore miles", row.get("onshore_miles"))]
    elif kind == "group":
        facts = [("Pipelines", system), ("Most common causes", ", ".join(_sentence(c)
                                                                       for c in row.get("top_causes") or []))]
    elif kind == "order":
        facts = [("Date", _day(row.get("date"))), ("Case", row.get("cpf"))]
    return [[name, value if isinstance(value, str) else _number(value)] for name, value in facts
            if value is not None and value != ""]


def _dollars(value: Any) -> str | None:
    return f"${value:,.0f}" if isinstance(value, (int, float)) and value else None


def _ranks(result: dict[str, Any], rows: dict[str, tuple[str, dict[str, Any]]]) -> dict[str, int]:
    """The place each record has in the result: a brief's units, or the items of an answer that is a ranking."""
    if "ranking" in result:
        named = [str(unit.get("operator", "")).strip() for unit in result.get("ranking") or []
                 if isinstance(unit, dict)]
    else:
        value = result.get("result") or {}
        named = [str(item).strip() for item in value.get("items") or []] if value.get("kind") == "ranking" else []
    by_name: dict[str, str] = {}
    for iri, (kind, row) in rows.items():
        for name in ({"operator": ("operator_id", "name"), "rule": ("number",), "cause": ("label",)}.get(kind, ())):
            by_name.setdefault(_words(row.get(name)).lower(), iri)
    ranks: dict[str, int] = {}
    for place, name in enumerate(named, start=1):
        if name.lower() in by_name:
            ranks.setdefault(by_name[name.lower()], place)
    return ranks


def _groups(iris: Iterable[str], edges: list[dict[str, str]]) -> list[list[str]]:
    """The records in groups that hang together, each group's best-linked record first."""
    near: dict[str, set[str]] = {iri: set() for iri in iris}
    for edge in edges:
        if edge["source"] in near and edge["target"] in near:
            near[edge["source"]].add(edge["target"])
            near[edge["target"]].add(edge["source"])
    groups, seen = [], set()
    for start in near:
        if start in seen:
            continue
        group, waiting = [], [start]
        seen.add(start)
        while waiting:
            iri = waiting.pop()
            group.append(iri)
            fresh = near[iri] - seen
            seen |= fresh
            waiting += sorted(fresh)
        groups.append(sorted(group, key=lambda iri: (-len(near[iri]), iri)))
    return groups


def _main(rows: dict[str, tuple[str, dict[str, Any]]], edges: list[dict[str, str]], ranks: dict[str, int],
          named_rules: set[str]) -> set[str]:
    """The records drawn at first: all of a small picture; of a large one, what is ranked with a few of the records
    nearest to it, the rules a brief names and the newest cases and incidents before the others."""
    if len(rows) <= MAIN:
        return set(rows)
    near: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        near[edge["source"]].append(edge["target"])
        near[edge["target"]].append(edge["source"])
    kind_of = {iri: kind for iri, (kind, _) in rows.items()}
    day = {iri: str(row.get("opened") or row.get("date") or "") for iri, (_, row) in rows.items()}
    start = sorted(ranks, key=lambda iri: ranks[iri]) or [max(rows, key=lambda iri: (len(near[iri]), iri))]
    chosen = dict.fromkeys(start[:MAIN])

    def take(iris: Iterable[str], most: int) -> list[str]:
        taken = [iri for iri in dict.fromkeys(iris) if iri not in chosen][:max(0, min(most, MAIN - len(chosen)))]
        chosen.update(dict.fromkeys(taken))
        return taken

    for iri in start:
        take((n for n in near[iri] if kind_of[n] == "risk"), 1)
    for iri in start:
        cases = sorted((n for n in near[iri] if kind_of[n] == "case"), key=lambda n: day[n], reverse=True)
        cases.sort(key=lambda n: not named_rules & set(near[n]))  # stable: the newest first, those with a named rule ahead
        for case in take(cases, CASES):
            take(sorted((n for n in near[case] if kind_of[n] == "rule"), key=lambda n: n not in named_rules), RULES)
        take(sorted((n for n in near[iri] if kind_of[n] == "incident"), key=lambda n: day[n], reverse=True), INCIDENTS)
    take((iri for iri in rows if iri in named_rules), MAIN)
    if not ranks:  # nothing is ranked: fill up with what is linked best
        take(sorted(rows, key=lambda iri: (-len(near[iri]), iri)), MAIN)
    return set(chosen)


class EvidenceGraph:
    def __init__(self, graph: GraphTools):
        self.graph = graph

    def of(self, result: dict[str, Any], ledger: list[dict[str, Any]]) -> dict[str, Any]:
        """The records behind a result and the links between them, as plain data: `nodes` (id, kind, title, facts,
        main, and rank when the result ranks it) and `edges` (source, target, says). One more node stands for the
        question; it leads to what the result ranks, and to one record of every group that nothing else reaches."""
        iris = cited_iris(result, ledger)

        def work(tx):
            found = {label: tx.run(record_query(label), iris=iris).data() for label in SHOWN}
            held = [row["iri"] for rows in found.values() for row in rows]
            return (found, tx.run(DIRECT, iris=held, types=list(LINKS)).data() if held else [],
                    tx.run(ALLEGED, iris=held).data() if held else [])

        (found, direct, alleged), build = self.graph._read(work)
        rows = {row["iri"]: (SHOWN[label][0], row) for label, group in found.items() for row in group}
        edges = [{"source": row["source"], "target": row["target"], "says": LINKS[row["type"]]} for row in direct
                 if row["source"] != row["target"]]
        edges += [{"source": row["source"], "target": row["target"], "says": ALLEGES} for row in alleged]
        ranks = _ranks(result, rows)
        named = {section_iri(str(rule.get("section", "")).strip()) for unit in result.get("ranking") or []
                 if isinstance(unit, dict) for rule in unit.get("rules_to_check") or [] if isinstance(rule, dict)}
        main = _main(rows, edges, ranks, named)
        nodes: list[dict[str, Any]] = []
        for iri, (kind, row) in rows.items():
            node = {"id": iri, "kind": kind, "title": _title(kind, row), "facts": _facts(kind, row),
                    "main": iri in main}
            if iri in ranks:
                node["rank"] = ranks[iri]
            if kind == "rule" and row.get("number"):
                node["link"] = f"https://www.ecfr.gov/current/title-49/section-{row['number']}"
            nodes.append(node)
        if nodes:
            asked = {iri: f"ranked {place}" for iri, place in ranks.items()}
            for reachable in (main, set(rows)):  # the first picture hangs together on its own, and so does the whole
                known = edges + [{"source": QUESTION, "target": iri, "says": says} for iri, says in asked.items()]
                for group in _groups([QUESTION, *(iri for iri in rows if iri in reachable)], known):
                    if QUESTION not in group:
                        asked[group[0]] = "looked at"
            nodes.insert(0, {"id": QUESTION, "kind": QUESTION, "title": "The question", "facts": [], "main": True})
            edges = [{"source": QUESTION, "target": iri, "says": says} for iri, says in asked.items()] + edges
        return {"build_id": build, "nodes": nodes, "edges": edges}
