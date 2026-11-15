"""The rule tools: sections by topic, the references between sections, and a section's wording on a date.

They read the rules store (GraphDB when it holds the latest build, rdflib otherwise: every result's values say which)
and, for the topic search, the `rule_chunks` vector index in Neo4j. Bindings go to the store as VALUES clauses.
"""

from __future__ import annotations

import re
from datetime import date
from time import monotonic

from rdflib import URIRef

from phmsa_kg.analytics.graph import AS_OF_LATEST
from phmsa_kg.cfr.versions import version_in_force
from phmsa_kg.facts.models import SectionVersion
from phmsa_kg.ids import section_iri
from phmsa_kg.mcp_server import guards
from phmsa_kg.mcp_server.evidence import Evidence, evidence
from phmsa_kg.mcp_server.graph_tools import CANDIDATES, TEXT_CHARS, GraphTools
from phmsa_kg.mcp_server.rules import RulesError, RulesStore

MAX_DEPTH = 3
NUMBER = re.compile(r"\d{2,3}\.\d+[a-z]?")
NO_STORE = "no rules store: there is no build to read (run phmsa-kg build)"

SECTIONS_BY_TOPIC = """
SELECT ?section ?number ?title ?subpart_title ?part WHERE {
  #BINDINGS#
  ?section a kg:Section ; kg:sectionNumber ?number ; rdfs:label ?title ; kg:part ?part .
  OPTIONAL { ?section kg:subpartTitle ?subpart_title }
  FILTER(CONTAINS(LCASE(STR(?title)), ?topic) || CONTAINS(LCASE(STR(COALESCE(?subpart_title, ""))), ?topic))
} ORDER BY ?number LIMIT 50
"""

SECTION_INFO = """
SELECT ?number ?title ?part ?subpart_title ?complete WHERE {
  #BINDINGS#
  ?section kg:sectionNumber ?number ; rdfs:label ?title ; kg:part ?part .
  OPTIONAL { ?section kg:subpartTitle ?subpart_title }
  OPTIONAL { ?section kg:amendmentsComplete ?complete }
}
"""

AMENDED = """
SELECT ?day WHERE { #BINDINGS#
  ?section kg:amendedOn ?day } ORDER BY ?day LIMIT 50
"""

VERSIONS = """
SELECT ?version ?from ?until ?removed ?substantive ?text WHERE {
  #BINDINGS#
  ?version kg:versionOf ?section ; kg:inForceFrom ?from ; kg:removed ?removed ; kg:substantive ?substantive .
  OPTIONAL { ?version kg:inForceUntil ?until }
  OPTIONAL { ?version kg:text ?text }
} ORDER BY DESC(?from) LIMIT 50
"""  # the newest 50: a section with more keeps the wordings nearest today

REFERENCES = """
SELECT ?number ?to_number ?to_title WHERE {
  #BINDINGS#
  ?section kg:sectionNumber ?number ; kg:refersTo ?target .
  ?target kg:sectionNumber ?to_number ; rdfs:label ?to_title .
} ORDER BY ?number ?to_number LIMIT """ + str(guards.MAX_ROWS + 1)  # one level's references; one row more, to know

RULE_CHUNKS = """
CALL db.index.vector.queryNodes('rule_chunks', $k, $vector) YIELD node, score
MATCH (s:Section)-[:HAS_TEXT]->(node)
WHERE $part IS NULL OR s.part = $part
RETURN s.iri AS iri, s.number AS number, s.title AS title, substring(node.text, 0, $chars) AS excerpt, score
ORDER BY score DESC, number LIMIT $k
"""
RULE_INDEX = "SHOW INDEXES YIELD name, state WHERE name = 'rule_chunks' AND state = 'ONLINE' RETURN name"


def section_number(text: str) -> str | None:
    """`195.452(b)`, `§ 195.452` and `49 CFR 195.452` all give `195.452`."""
    found = NUMBER.search(text.lower())
    return found.group(0) if found else None


def _day(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


class RulesTools:
    def __init__(self, graph: GraphTools):
        self.graph = graph

    @property
    def rules(self) -> RulesStore:
        if self.graph.rules is None:
            raise RulesError(NO_STORE)
        return self.graph.rules

    def _versions(self, number: str) -> list[SectionVersion]:
        """The section's newest 50 wordings, oldest first."""
        rows = self.rules.select(VERSIONS, {"section": URIRef(section_iri(number))})
        versions = [SectionVersion(iri=r["version"], section_number=number, in_force_from=_day(r["from"]),
                                   in_force_until=_day(r["until"]) if r.get("until") else None,
                                   substantive=bool(r["substantive"]), removed=bool(r["removed"]), text=r.get("text"))
                    for r in rows]
        return sorted(versions, key=lambda version: version.in_force_from)

    def _excerpt(self, number: str) -> str | None:
        """The start of the wording in force now, or None when the section has none."""
        for version in reversed(self._versions(number)):
            if version.in_force_until is None and not version.removed and version.text:
                return version.text[:TEXT_CHARS]
        return None

    def _chunks(self, topic: str, part: int | None) -> tuple[list[dict], str | None]:
        """The nearest rule chunks, or why there are none."""
        embedder = self.graph.embedder
        if embedder is None:
            return [], "no vector index"
        k = CANDIDATES
        vector = embedder.embed([topic])[0]  # before the transaction: the model's time isn't the query's

        def work(tx):
            if not tx.run(RULE_INDEX).data():
                return None
            return tx.run(RULE_CHUNKS, k=k, vector=vector, part=part, chars=TEXT_CHARS).data()

        rows, _ = self.graph._read(work)
        return ([], "no vector index") if rows is None else (rows, None)

    def sections_for_topic(self, topic: str, part: int | None = None) -> Evidence:
        """Sections whose title or subpart title holds the topic, then the nearest rule chunks, merged: at most 10
        sections with number, title and a 2,000-character excerpt."""
        arguments = {"topic": topic, "part": part}
        rules = self.rules
        words = topic.strip().lower()
        titled = rules.select(SECTIONS_BY_TOPIC, {"topic": words, "part": part}) if words else []
        found: dict[str, dict] = {}
        for row in titled[:CANDIDATES]:
            found[row["number"]] = {"number": row["number"], "title": row["title"], "iri": str(row["section"]),
                                    "subpart_title": row.get("subpart_title"), "matched": "title",
                                    "excerpt": self._excerpt(row["number"])}
        chunks, no_index = self._chunks(topic, part) if words else ([], None)
        for row in chunks:
            if row["number"] not in found and len(found) < CANDIDATES:
                found[row["number"]] = {"number": row["number"], "title": row["title"], "iri": row["iri"],
                                        "matched": "text", "excerpt": row["excerpt"]}
        values = {"found": bool(found), "store": rules.store, "sections": list(found.values())}
        if no_index:
            values["vector_search"] = no_index
        return evidence("sections_for_topic", arguments, values, [s["iri"] for s in found.values()], rules.build_id)

    def follow_references(self, section: str, depth: int = 1) -> Evidence:
        """The `refersTo` chain from a section: each section it refers to, and those they refer to, down to depth 3.
        One query a level, with the level's sections in one VALUES list; at most 50 references, and none started
        after the time limit. `truncated` says when references were left out."""
        number = section_number(section)
        depth = max(1, min(depth, MAX_DEPTH))
        arguments = {"section": number or section, "depth": depth}
        rules = self.rules
        deadline = monotonic() + guards.TIMEOUT
        edges: list[dict] = []
        seen, frontier = {number}, [number] if number else []
        truncated, reason = False, None
        for level in range(1, depth + 1):
            if not frontier:
                break
            if monotonic() >= deadline:
                truncated, reason = True, f"stopped at the {guards.TIMEOUT}-second time limit before depth {level}"
                break
            following: list[str] = []
            for row in rules.select(REFERENCES, [{"section": URIRef(section_iri(n))} for n in frontier]):
                if len(edges) == guards.MAX_ROWS:
                    truncated = True
                    break
                edges.append({"from": row["number"], "to": row["to_number"], "title": row["to_title"], "depth": level})
                if row["to_number"] not in seen:
                    seen.add(row["to_number"])
                    following.append(row["to_number"])
            if truncated:
                break
            frontier = following
        values = {"found": bool(edges), "store": rules.store, "references": edges, "truncated": truncated}
        if reason:
            values["reason"] = reason
        sources = [section_iri(n) for n in dict.fromkeys(e["to"] for e in edges)]
        return evidence("follow_references", arguments, values, sources, rules.build_id)

    def section_text(self, section: str, on: date | None = None) -> Evidence:
        """The wording of a section in force on a date (the as-of date when none is given) with the dates of every
        wording held. Where the rule of `version_in_force` can't say which wording applied (before the eCFR's
        history, or an incomplete amendment record), there is no wording and `wording_may_differ` is true."""
        number = section_number(section)
        on = on or AS_OF_LATEST
        arguments = {"section": number or section, "on": on.isoformat()}
        rules = self.rules
        if number is None:
            return evidence("section_text", arguments, {"found": False, "store": rules.store}, [], rules.build_id)
        iri = URIRef(section_iri(number))
        info = rules.select(SECTION_INFO, {"section": iri})
        if not info:
            return evidence("section_text", arguments, {"found": False, "store": rules.store}, [], rules.build_id)
        head = info[0]
        versions = self._versions(number)
        complete = head.get("complete")  # nothing says it is complete, so absent counts as partial
        amended = [_day(r["day"]) for r in rules.select(AMENDED, {"section": iri})] if complete else None
        chosen = version_in_force(on, versions, amended)
        version = next((v for v in versions if v.iri == chosen), None)
        values = {"found": True, "store": rules.store, "number": number, "title": head["title"],
                  "subpart_title": head.get("subpart_title"), "on": on.isoformat(),
                  "versions": [{"from": v.in_force_from.isoformat(),
                                "until": v.in_force_until.isoformat() if v.in_force_until else None,
                                "removed": v.removed} for v in versions]}
        if version is None or version.text is None:
            values["wording_may_differ"] = True
            values["reason"] = ("no wording held applies on that date: it is before the eCFR's history, the section "
                                "was amended around then, its amendment record is incomplete, or it was removed")
        else:
            values |= {"wording_may_differ": False, "version_from": version.in_force_from.isoformat(),
                       "version_until": version.in_force_until.isoformat() if version.in_force_until else None,
                       "wording": version.text[:TEXT_CHARS], "wording_truncated": len(version.text) > TEXT_CHARS}
        return evidence("section_text", arguments, values, [str(iri), *([version.iri] if version else [])], rules.build_id)

