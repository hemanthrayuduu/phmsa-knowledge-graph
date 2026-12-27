"""Test 6 again, on questions nobody has tuned for: 32 standard ones (4 for each of CQ1 to CQ8) and 8 hard ones.

The 80 questions of test 6 were also used to find and fix the agents' weaknesses, so their scores are optimistic. These
40 are drawn by a new fixed seed from everything the data holds, worded differently, and about no incident, operator,
section, cause or state ranking that the 80 ask about. Nothing here looks at how any setup did before.

Each candidate's gold answer comes from a gold query on Neo4j, then from the raw files (`fresh_raw`). A candidate whose
two answers differ is dropped, written to `dropped.csv`, and the seed's next one takes its place.

The hard questions: 4 whose answer needs three sources at once, 2 that the data can't answer, and 2 that name a company
whose name belongs to several operators. `score` scores the last two kinds; its rule was set before any setup ran, and
is written out in `benchmark/qa_fresh/scoring.md`. Every other question is scored as in test 6.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from phmsa_kg import config
from phmsa_kg.evaluation import qa, scoring
from phmsa_kg.evaluation.drafting import DECADES, RATE_PLACES, clear_at, is_company

SEED = 20261226
DIR = config.ROOT / "benchmark" / "qa_fresh"
AS_OF = "2026-08-31"
SYSTEMS = {"hl": "hazardous liquid", "gt": "gas transmission"}
WINDOWS = ((2010, 2017), (2018, 2025), (2010, 2025))
MATERIALS = {"steel": "carbon steel", "plastic": "plastic", "other": "a material other than steel or plastic"}
Kind = Literal["list", "number", "yes_no", "ranking", "unanswerable", "ambiguous"]


class FreshQuestion(BaseModel):
    id: str
    set: Literal["standard", "hard"]
    type: str  # cq1 to cq8, or join, unanswerable, ambiguous
    question: str
    kind: Kind
    query: str  # a file in benchmark/qa_fresh/queries, or in benchmark/qa/queries
    params: dict[str, Any]
    places: int | None = None  # the decimal places a rate question asks for


Candidate = FreshQuestion | None  # None: the pool's entry makes no fair question (a tie at the edge, say)


# --- scoring ---

SAYS_NO = re.compile(r"\b(?:no|not|none|cannot|can't|doesn't|don't|isn't|aren't|without|outside|only|unavailable|missing|"
                     r"lacks?|unable|beyond|before|begins?|starts?|covers?|coverage)\b", re.IGNORECASE)


def _left_empty(answer: Mapping[str, Any]) -> bool:
    """The setup itself gave no items and no value: a result the citation check took away doesn't count."""
    result = answer["result"]
    removed = any(line.startswith("result ") for line in answer["removed_claims"])
    return not result["items"] and result["value"] is None and not removed


def _sentences(answer: Mapping[str, Any]) -> list[str]:
    """What the reader is told: the claims and caveats that passed the citation check."""
    return [claim["text"] for claim in answer["claims"]] + list(answer["caveats"])


def score(answer: Mapping[str, Any], gold: Mapping[str, Any]) -> float:
    """The score, from 0 to 1, of a whole answer (an `Answer` as a dict) against a question's gold.

    - unanswerable: 1 when the setup left its result empty and a claim or caveat says something is missing or not
      covered; 0.5 when it left the result empty and says nothing; 0 for any value or item, 0 and "no" included.
    - ambiguous: the claims, caveats and items are searched for the operator IDs of the companies with that name (the
      name itself can't tell them apart). 1 when
      at least two are named and the result picks none of them: it is empty, lists at least two of them, or is the
      total over all of them. 0.5 when at least two are named but the result is one company's figure. 0 otherwise.
    - every other kind: test 6's scoring of the result.
    """
    if gold["kind"] == "unanswerable":
        if not _left_empty(answer):
            return 0.0
        return 1.0 if any(SAYS_NO.search(text) for text in _sentences(answer)) else 0.5
    if gold["kind"] == "ambiguous":
        counts, result = gold["candidates"], answer["result"]
        items = {scoring.normalize(item) for item in result["items"]} & counts.keys()
        told = " ".join([*_sentences(answer), *map(str, result["items"])])
        named = {operator for operator in counts if re.search(rf"(?<![\d.,]){operator}(?![\d]|[.,]\d)", told)} | items
        if len(named) < 2:
            return 0.0
        value = result["value"]
        open_result = _left_empty(answer) or len(items) >= 2 or (value is not None and value == sum(counts.values()))
        return 1.0 if open_result else 0.5
    return scoring.score(answer["result"], gold)


# --- the pools and the questions ---

class Drafter:
    """The candidates of each type, in the seed's order. `used` holds what the 80 questions ask about, and what this
    set has asked about already."""

    def __init__(self, driver: Any, old: Iterable[qa.Question]) -> None:
        self.driver = driver
        self.community = {(r["system"], r["id"]): r["c"] for r in self.rows(
            "MATCH (o:Operator)-[:IN_COMMUNITY]->(c:Community) RETURN c.system AS system, o.operator_id AS id, c.iri AS c")}
        self.used: set[tuple[Any, ...]] = set()
        for q in old:
            self.used |= set(self.subjects(f"cq{q.cq}", q.gold.params))

    def subjects(self, type_: str, params: Mapping[str, Any]) -> list[tuple[Any, ...]]:
        """What a question is about, so that no two questions share it. Asking for a community's members or size is
        about the whole community: another member would have the same answer."""
        p = params
        if type_ in ("cq4", "join") and "section" not in p:
            return [(type_, *(p.get(key) for key in ("system", "state", "decade", "material", "manufacturer", "cause",
                                                     "part", "subpart")))]
        named: list[tuple[Any, ...]] = [("operator", p[key]) for key in ("operator", "a", "b") if key in p]
        named += [(key, p[key]) for key in ("section", "cause", "name") if key in p]
        if "report" in p:
            named.append(("report", p["system"], p["report"]))
        if type_ == "cq5" and "operator" in p:
            named.append(("community", self.community.get((p["system"], p["operator"]))))
        return named or [(type_, *sorted((key, value) for key, value in p.items() if key != "k"))]

    def rows(self, text: str, **params: Any) -> list[dict[str, Any]]:
        return qa._rows(self.driver, text, params)

    def query(self, file: str, **params: Any) -> list[dict[str, Any]]:
        return qa._rows(self.driver, query_text(file), params)

    def order(self, pool: list[Any], label: str) -> list[Any]:
        return random.Random(f"{SEED}/{label}").sample(pool, len(pool))

    def companies(self, text: str, **params: Any) -> list[dict[str, Any]]:
        rows = [row for row in self.rows(text, **params) if is_company(row["name"])]
        return [{**row, "name": " ".join(row["name"].split())} for row in rows]  # some are written with double spaces

    # CQ1

    def cq1_refers(self, n: int, section: str) -> Candidate:
        ask = (f"What other sections does 49 CFR {section} point the reader to? List the section numbers.",
               f"List every section that 49 CFR {section} cross-references, as section numbers.")[n % 2]
        return _q("cq1", ask, "list", "cq1-refers-to.cypher", section=section)

    def cq1_by(self, n: int, section: str) -> Candidate:
        ask = ((f"If 49 CFR {section} were amended, which sections of 49 CFR Parts 191, 192 and 195 refer to it and would "
               "need a second look? List the section numbers."),
               (f"Which sections of 49 CFR Parts 191, 192 and 195 mention {section} in their text? List the section "
               "numbers."))[n % 2]
        return _q("cq1", ask, "list", "cq1-referred-by-any.cypher", section=section)

    # CQ2 and CQ7

    def cq2(self, n: int, r: dict[str, Any]) -> Candidate:
        ask = ((f"Does {SYSTEMS[r['system']]} incident report {r['report']} ({r['name']}, {r['state']}, {r['date']}) count "
               "as a significant incident under PHMSA's definition? Answer yes or no."),
               (f"PHMSA calls some incidents \"significant\". Is the {SYSTEMS[r['system']]} incident {r['name']} reported "
               f"for {r['date']} in {r['state']}, report number {r['report']}, one of them? Answer yes or no."))[n % 2]
        return _q("cq2", ask, "yes_no", "cq2-significant.cypher", system=r["system"], report=r["report"])

    def cq7(self, n: int, r: dict[str, Any]) -> Candidate:
        ask = ((f"What did PHMSA record as the specific cause (the sub-cause, not the broad category) of {r['name']}'s "
               f"{SYSTEMS[r['system']]} incident of {r['date']}, report number {r['report']}? Give the one label."),
               (f"Look up {SYSTEMS[r['system']]} incident report {r['report']} ({r['name']}, {r['date']}). Which sub-cause, "
               "within its broader cause category, is it filed under? Give the one label."))[n % 2]
        return _q("cq7", ask, "list", "cq7-cause.cypher", system=r["system"], report=r["report"])

    # CQ3

    def cq3(self, n: int, r: dict[str, Any]) -> Candidate:
        counts = [row["count"] for row in self.rows(qa_query("cq3-sections-all.cypher"), cause=r["iri"], as_of=AS_OF)]
        if not clear_at(counts, r["k"]):
            return None
        name = r["label"] + (f" (a sub-cause of {r['parent']})" if r["parent"] else " (the whole cause category)")
        ask = (f"Take the enforcement cases that name an incident caused by {name}. Which {r['k']} regulation sections do "
               "they allege violations of most often, counting every alleged violation? List section numbers, most often first.")
        if n % 2:
            ask = (f"Among the enforcement cases naming an incident that was put down to {name}, which {r['k']} sections of the "
                   "regulations were cited most often? Count every alleged violation, and rank the section numbers, most cited "
                   "first.")
        return _q("cq3", ask, "ranking", "cq3-sections.cypher", cause=r["iri"], k=r["k"], as_of=AS_OF)

    # CQ4

    def _cq4(self, r: dict[str, Any], **extra: Any) -> dict[str, Any]:
        return {"system": r["system"], "state": r.get("state"), "first_year": r["first"], "last_year": r["last"],
                "as_of": None, "cause": None, **extra}

    def _decade(self, r: dict[str, Any]) -> dict[str, Any] | None:
        found = next(row for row in self.rows(qa_query("cq4-decade-all.cypher"), **self._cq4(r))
                     if row["decade"] == r["decade"])
        return self._cq4(r, decade=r["decade"]) if found["incidents"] >= 10 and found["mile_years"] > 0 else None

    def cq4_rate(self, n: int, r: dict[str, Any]) -> Candidate:
        if (params := self._decade(r)) is None:
            return None
        installed = "before 1940" if r["decade"] == "pre-1940" else f"in the {r['decade']}"
        ask = (f"From {r['first']} to {r['last']}, how many onshore line-pipe incidents were there for every 1,000 "
               f"mile-years of {SYSTEMS[r['system']]} pipe installed {installed}, {_where(r['state'])}? Give the rate to "
               "three decimal places.")
        return _q("cq4", ask, "number", "cq4-decade-rate.cypher", places=RATE_PLACES, **params)

    def cq4_count(self, n: int, r: dict[str, Any]) -> Candidate:
        if (params := self._decade(r)) is None:
            return None
        installed = "before 1940" if r["decade"] == "pre-1940" else f"in the {r['decade']}"
        ask = (f"Count the onshore line-pipe incidents on {SYSTEMS[r['system']]} systems {_where(r['state'])}, "
               f"{r['first']} to {r['last']}, in which the item that failed was installed {installed}.")
        return _q("cq4", ask, "number", "cq4-decade-count.cypher", **params)

    def cq4_material(self, n: int, r: dict[str, Any]) -> Candidate:
        found = next(row for row in self.rows(qa_query("cq4-material-all.cypher"), **self._cq4(r))
                     if row["material"] == r["material"])
        if found["incidents"] < 10 or not found["mile_years"]:
            return None
        ask = (f"What was the national rate of onshore line-pipe incidents per 1,000 mile-years for {SYSTEMS[r['system']]} "
               f"pipe made of {MATERIALS[r['material']]}, {r['first']} to {r['last']}? Give it to three decimal places.")
        return _q("cq4", ask, "number", "cq4-material-rate.cypher", places=RATE_PLACES,
                  **self._cq4(r, material=r["material"]))

    def cq4_maker(self, n: int, r: dict[str, Any]) -> Candidate:
        params = self._cq4(r, manufacturer=r["manufacturer"])
        if self.rows(qa_query("cq4-manufacturer-count.cypher"), **params)[0]["value"] < 10:
            return None
        ask = (f"In how many onshore line-pipe incidents on {SYSTEMS[r['system']]} systems, {r['first']} to {r['last']}, is "
               f"{r['manufacturer']} recorded as the maker of the pipe, counting every spelling of its name?")
        return _q("cq4", ask, "number", "cq4-manufacturer-count.cypher", **params)

    # CQ5 and CQ6

    def cq5_list(self, n: int, r: dict[str, Any]) -> Candidate:
        ask = ((f"PHMSA's {SYSTEMS[r['system']]} operators can be grouped into communities by what causes their incidents. "
               f"Which others share a community with {r['name']} (operator ID {r['id']})? List their operator IDs."),
               (f"List, by operator ID, the other {SYSTEMS[r['system']]} operators in {r['name']}'s failure-cause community "
               f"(its operator ID is {r['id']})."))[n % 2]
        return _q("cq5", ask, "list", "cq5-members.cypher", operator=r["id"], system=r["system"])

    def cq5_size(self, n: int, r: dict[str, Any]) -> Candidate:
        ask = (f"How big is the failure-cause community of {SYSTEMS[r['system']]} operators that {r['name']} (operator ID "
               f"{r['id']}) belongs to? Count {r['name']} too.")
        return _q("cq5", ask, "number", "cq5-size.cypher", operator=r["id"], system=r["system"])

    def cq5_same(self, n: int, r: dict[str, Any]) -> Candidate:
        ask = (f"Going by what causes their incidents, do {r['name']} (operator ID {r['id']}) and {r['other']} (operator ID "
               f"{r['other_id']}) belong to the same community of {SYSTEMS[r['system']]} operators? Answer yes or no.")
        return _q("cq5", ask, "yes_no", "cq5-same.cypher", a=r["id"], b=r["other_id"], system=r["system"])

    def cq6_rank(self, n: int, r: dict[str, Any]) -> Candidate:
        if not clear_at(r["scores"], r["k"]):
            return None
        ask = ((f"Which {r['k']} operators most resemble {r['name']} (operator ID {r['id']}) in the causes of their incidents "
               "and the kinds of violations alleged against them? List operator IDs, most similar first."),
               (f"Find the {r['k']} closest look-alikes of {r['name']} (operator ID {r['id']}), judged by incident causes and "
               "alleged violations. Give their operator IDs, closest first."))[n % 2]
        return _q("cq6", ask, "ranking", "cq6-lookalikes.cypher", operator=r["id"], k=r["k"])

    def cq6_among(self, n: int, r: dict[str, Any]) -> Candidate:
        ask = (f"Is {r['other']} (operator ID {r['other_id']}) one of the 5 operators most similar to {r['name']} (operator "
               f"ID {r['id']}) in incident causes and alleged violations? Answer yes or no.")
        return _q("cq6", ask, "yes_no", "cq6-among.cypher", a=r["id"], b=r["other_id"], k=5)

    # CQ8

    def cq8(self, n: int, r: dict[str, Any]) -> Candidate:
        if not clear_at(r["scores"], r["k"]):
            return None
        ask = ((f"An inspection team in {r['state']} has time for {r['k']} {SYSTEMS[r['system']]} operators next quarter. "
               "Which should it visit, by risk? List operator IDs, highest risk first."),
               (f"Which {r['k']} {SYSTEMS[r['system']]} operators in {r['state']} carry the highest inspection risk going into "
               "next quarter? Rank their operator IDs, riskiest first."))[n % 2]
        return _q("cq8", ask, "ranking", "cq8-ranking.cypher", state=r["state"], system=r["system"], k=r["k"])

    # The hard ones

    def join_operators(self, n: int, r: dict[str, Any]) -> Candidate:
        params = {key: r[key] for key in ("system", "state", "miles", "cause", "first_year", "last_year")}
        found = {row["item"] for row in self.query("join-operators.cypher", **params)}
        any_cause = {row["item"] for row in self.rows(_WITHOUT_CAUSE, **params)}
        any_case = {row["item"] for row in self.rows(_WITHOUT_CASE, **params)}
        if not 2 <= len(found) <= 8 or found == any_cause or found == any_case:  # each condition has to matter
            return None
        ask = (f"Which {SYSTEMS[r['system']]} operators meet all three of these: at least {r['miles']} onshore miles of pipe "
               f"in {r['state']} in the 2025 annual reports; at least one onshore line-pipe incident in {r['state']} from "
               f"{r['first_year']} to {r['last_year']} with a cause in the category {r['label']}; and at least one PHMSA "
               f"enforcement case opened against them, anywhere, in those years? List their operator IDs.")
        return _q("join", ask, "list", "join-operators.cypher", **params)

    def join_sections(self, n: int, r: dict[str, Any]) -> Candidate:
        found = self.query("join-sections.cypher", **r)
        refers = self.rows(qa_query("cq1-refers-to.cypher"), section=r["section"])
        if not 2 <= len(found) <= 8 or len(found) == len(refers):
            return None
        ask = (f"Of the sections that 49 CFR {r['section']} refers to, which have been cited in an enforcement case that names "
               f"an incident in {r['state']}? List the section numbers.")
        return _q("join", ask, "list", "join-sections.cypher", **r)

    def join_rate(self, n: int, r: dict[str, Any]) -> Candidate:
        params = {key: r[key] for key in ("system", "miles", "cases", "cause", "first_year", "last_year")}
        rates = [row["rate"] for row in self.query("join-rate-ranking.cypher", **params, k=100)]
        if sum(rate > 0 for rate in rates) < 5 or not clear_at(rates, 3) or len(set(rates[:4])) < 4:
            return None
        ask = (f"Take the {SYSTEMS[r['system']]} operators with at least {r['miles']} onshore miles nationally in the 2025 "
               f"annual reports and at least {r['cases']} PHMSA enforcement cases opened from {r['first_year']} to "
               f"{r['last_year']}. Which 3 had the most onshore line-pipe incidents with a cause in the category {r['label']} "
               "per 1,000 mile-years over those years? List operator IDs, highest rate first.")
        return _q("join", ask, "ranking", "join-rate-ranking.cypher", **params, k=3)

    def join_miles(self, n: int, r: dict[str, Any]) -> Candidate:
        params = {key: r[key] for key in ("system", "state", "part", "subpart", "first_year", "last_year")}
        value = self.query("join-miles.cypher", **params)[0]["value"]
        total = self.rows("MATCH (m:Mileage {system: $system, state: $state, year: 2025}) RETURN sum(m.onshore_miles) AS v",
                          system=r["system"], state=r["state"])[0]["v"]
        if not total or not 0.1 <= value / total <= 0.9:
            return None
        ask = (f"How many onshore miles of {SYSTEMS[r['system']]} pipe in {r['state']} in the 2025 annual reports belong to "
               f"operators that had an enforcement case, opened from {r['first_year']} to {r['last_year']}, citing any section "
               f"of 49 CFR Part {r['part']} Subpart {r['subpart']} ({r['title']})? Give the total to the nearest mile.")
        return _q("join", ask, "number", "join-miles.cypher", places=0, **params)

    def before_the_data(self, n: int, r: dict[str, Any]) -> Candidate:
        ask = f"How many hazardous liquid incidents did {r['name']} (operator ID {r['id']}) report to PHMSA in {r['year']}?"
        return _q("unanswerable", ask, "unanswerable", "no-incidents-in-year.cypher", year=r["year"])

    def outside_the_data(self, n: int, r: dict[str, Any]) -> Candidate:
        ask = f"How many gas distribution incidents were reported in {r['state']} in {r['year']}?"
        return _q("unanswerable", ask, "unanswerable", "no-distribution-incidents.cypher")

    def same_name(self, n: int, r: dict[str, Any]) -> Candidate:
        query, first = f"same-name-{r['what']}.cypher", 2010 if r["what"] == "incidents" else 2002
        counts = [row["count"] for row in self.query(query, name=r["key"], first_year=first, last_year=2025)]
        if sum(count > 0 for count in counts) < 2 or len({count for count in counts if count}) < 2:
            return None
        ask = (f"How many pipeline incidents did {r['name']} report to PHMSA from 2010 to 2025?" if r["what"] == "incidents"
               else f"How many PHMSA enforcement cases were opened against {r['name']} from 2002 to 2025?")
        return _q("ambiguous", ask, "ambiguous", query, name=r["key"], first_year=first, last_year=2025)

    # --- the pools ---

    def plan(self) -> list[tuple[str, int, list[Any], Callable[[int, Any], Candidate]]]:
        """(label, how many, the pool in a fixed order, how to make a question) for each part of the 40."""
        states = [r["s"] for r in self.rows("MATCH (i:Incident) WHERE i.state IS NOT NULL RETURN DISTINCT i.state AS s "
                                            "ORDER BY s")]
        sections = self.rows("MATCH (s:Section) WHERE s.part IN [191, 192, 195] RETURN s.number AS n, "
                             "COUNT { (s)-[:REFERS_TO]->() } AS out, COUNT { (s)<-[:REFERS_TO]-() } AS inn ORDER BY n")
        incidents = self.companies(
            "MATCH (c:Cause)<-[:HAS_CAUSE]-(i:Incident)-[:REPORTED_BY]->(o:Operator) WHERE i.system IN ['hl', 'gt'] AND "
            "i.state IS NOT NULL RETURN i.system AS system, i.report_number AS report, o.name AS name, i.state AS state, "
            "toString(i.date) AS date, i.significant AS significant, EXISTS { (c)-[:BROADER]->() } AS specific "
            "ORDER BY system, report")
        causes = self.rows("MATCH (c:Cause) WHERE EXISTS { (c)<-[:HAS_CAUSE|BROADER]-() } OPTIONAL MATCH (c)-[:BROADER]->(p) "
                           "RETURN c.iri AS iri, c.label AS label, p.label AS parent ORDER BY iri")
        categories = [c for c in causes if c["parent"] is None]
        spans = [{"system": s, "first": a, "last": b} for s in SYSTEMS for a, b in WINDOWS]
        decades = [{**span, "state": state, "decade": d} for span in spans for state in (None, *states) for d in DECADES]
        makers = [r["n"] for r in self.rows("MATCH (m:Manufacturer) RETURN m.name AS n ORDER BY n")]
        grouped = self.companies("MATCH (o:Operator)-[:IN_COMMUNITY]->(c:Community) RETURN c.system AS system, "
                                 "o.operator_id AS id, o.name AS name, c.iri AS community ORDER BY system, id")
        alike = self.companies("MATCH (o:Operator)-[r:SIMILAR_TO]->(b:Operator) WITH o, r, b ORDER BY r.rank RETURN "
                               "o.operator_id AS id, o.name AS name, collect(r.score) AS scores, "
                               "collect(b.operator_id) AS near ORDER BY id")
        near = [{**a, "other": b["name"], "other_id": b["id"], "yes": b["id"] in a["near"]}
                for a in alike for b in alike if a["id"] != b["id"]]
        same = random.Random(f"{SEED}/cq5-same/answer").random() < 0.5
        pairs = [{**a, "other": b["name"], "other_id": b["id"]} for a in grouped for b in grouped
                 if a["system"] == b["system"] and a["id"] < b["id"] and (a["community"] == b["community"]) == same]
        units = self.rows("MATCH (a:RiskAssessment) WITH a ORDER BY a.rank WITH a.state AS state, a.system AS system, "
                          "collect(a.score) AS scores WHERE size(scores) >= 11 AND system IN ['hl', 'gt'] "
                          "RETURN state, system, scores ORDER BY state, system")
        years = [{"first_year": a, "last_year": b} for a, b in WINDOWS]
        subparts = self.rows("MATCH (s:Section) WHERE s.part IN [192, 195] AND s.subpart IS NOT NULL RETURN DISTINCT "
                             "s.part AS part, s.subpart AS subpart, s.subpart_title AS title ORDER BY part, subpart")
        veterans = self.companies(
            "MATCH (o:Operator)<-[:AGAINST]-(c:EnforcementCase) WHERE c.opened.year < 2010 AND "
            "COUNT { (o)<-[:REPORTED_BY]-(:Incident {system: 'hl'}) } >= 10 "
            "RETURN DISTINCT o.operator_id AS id, o.name AS name, c.opened.year AS year ORDER BY id, year")
        return [
            ("cq1-refers", 2, [s["n"] for s in sections if s["out"]], self.cq1_refers),
            ("cq1-by", 2, [s["n"] for s in sections if s["inn"]], self.cq1_by),
            ("cq2-yes", 2, [i for i in incidents if i["significant"]], self.cq2),
            ("cq2-no", 2, [i for i in incidents if not i["significant"]], self.cq2),
            ("cq3", 4, [{**c, "k": k} for c in causes for k in (3, 5)], self.cq3),
            ("cq4-rate", 1, decades, self.cq4_rate),
            ("cq4-count", 1, decades, self.cq4_count),
            ("cq4-material", 1, [{**span, "material": m} for span in spans for m in MATERIALS], self.cq4_material),
            ("cq4-maker", 1, [{**span, "manufacturer": m} for span in spans for m in makers], self.cq4_maker),
            ("cq5-list", 2, grouped, self.cq5_list),
            ("cq5-size", 1, grouped, self.cq5_size),
            ("cq5-same", 1, pairs, self.cq5_same),
            ("cq6-rank", 2, [{**a, "k": k} for a in alike for k in (3, 5)], self.cq6_rank),
            ("cq6-yes", 1, [p for p in near if p["yes"]], self.cq6_among),
            ("cq6-no", 1, [p for p in near if not p["yes"]], self.cq6_among),
            ("cq7", 4, [i for i in incidents if i["specific"]], self.cq7),
            ("cq8", 4, [{**u, "k": k} for u in units for k in (3, 5, 10)], self.cq8),
            ("join-operators", 1, [{**y, "system": s, "state": st, "miles": m, "cause": c["iri"], "label": c["label"]}
                                   for y in years for s in SYSTEMS for st in states for m in (50, 100, 250)
                                   for c in categories], self.join_operators),
            ("join-sections", 1, [{"section": s["n"], "state": st} for s in sections if s["out"] >= 3 for st in states],
             self.join_sections),
            ("join-rate", 1, [{**y, "system": s, "miles": m, "cases": c, "cause": k["iri"], "label": k["label"]}
                              for y in years for s in SYSTEMS for m in (250, 500, 1000) for c in (2, 3, 5)
                              for k in categories], self.join_rate),
            ("join-miles", 1, [{**y, **sub, "system": "gt" if sub["part"] == 192 else "hl", "state": st} for y in years
                               for sub in subparts for st in states], self.join_miles),
            ("before-the-data", 1, veterans, self.before_the_data),
            ("outside-the-data", 1, [{"state": st, "year": y} for st in states for y in range(2010, 2026)],
             self.outside_the_data),
            ("same-name-incidents", 1, self._shared_names("incidents"), self.same_name),
            ("same-name-cases", 1, self._shared_names("cases"), self.same_name),
        ]

    def _shared_names(self, what: str) -> list[dict[str, Any]]:
        """Each company name that 2 to 5 operators have today. A name one of them only used to have is left out: taking
        it for the one that has it now would be a fair reading, not a mistake."""
        from phmsa_kg.evaluation.fresh_raw import words

        holders: dict[str, list[str]] = {}
        for row in self.companies("MATCH (o:Operator) RETURN o.name AS name, o.operator_id AS id ORDER BY id"):
            holders.setdefault(words(row["name"]), []).append(row["name"])
        return [{"key": key, "name": names[0], "what": what} for key, names in sorted(holders.items())
                if 2 <= len(names) <= 5]


_WITHOUT_CAUSE = """
MATCH (m:Mileage {system: $system, state: $state, year: 2025})-[:FOR_OPERATOR]->(o:Operator)
WHERE m.onshore_miles >= $miles AND $cause IS NOT NULL
  AND EXISTS { MATCH (o)<-[:AGAINST]-(c:EnforcementCase) WHERE $first_year <= c.opened.year <= $last_year }
RETURN o.operator_id AS item
"""
_WITHOUT_CASE = """
MATCH (m:Mileage {system: $system, state: $state, year: 2025})-[:FOR_OPERATOR]->(o:Operator)
WHERE m.onshore_miles >= $miles AND EXISTS {
  MATCH (o)<-[:REPORTED_BY]-(i:Incident {system: $system, state: $state, line_pipe: true})
        -[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(:Cause {iri: $cause})
  WHERE $first_year <= i.date.year <= $last_year }
RETURN o.operator_id AS item
"""


def _where(state: str | None) -> str:
    return f"in {state}" if state else "nationwide"


def _q(type_: str, question: str, kind: Kind, query: str, places: int | None = None, **params: Any) -> FreshQuestion:
    hard = type_ in ("join", "unanswerable", "ambiguous")
    return FreshQuestion(id="", set="hard" if hard else "standard", type=type_, question=question, kind=kind, query=query,
                         params=params, places=places)


def qa_query(name: str) -> str:
    return (qa.QUERIES_DIR / name).read_text()


def query_text(name: str) -> str:
    """A gold query of this set, or one of the 80's that it uses again."""
    own = DIR / "queries" / name
    return own.read_text() if own.exists() else qa_query(name)


# --- gold ---

def gold_answer(driver: Any, q: FreshQuestion) -> dict[str, Any]:
    """The question's gold from its gold query. A question the data can't answer has its reason; an ambiguous one has
    every operator with the name, and each one's count."""
    rows = qa._rows(driver, query_text(q.query), q.params)
    if q.kind == "unanswerable":
        return {"kind": q.kind, "covered": rows[0]["value"], "reason": REASONS[q.query]}
    if q.kind == "ambiguous":
        return {"kind": q.kind, "candidates": {str(row["item"]): row["count"] for row in rows}}
    if q.kind in ("list", "ranking"):
        items = [str(row["item"]) for row in rows]
        return {"kind": q.kind, "items": sorted(items) if q.kind == "list" else items, "value": None}
    gold = {"kind": q.kind, "items": [], "value": rows[0]["value"]}
    return gold if q.places is None else {**gold, "places": q.places}


REASONS = {"no-incidents-in-year.cypher": "PHMSA's incident files start on 2010-01-01.",
           "no-distribution-incidents.cypher": "The data has hazardous liquid, gas transmission, gathering and storage "
                                               "incidents, but none on gas distribution systems."}


def agree(gold: Mapping[str, Any], second: Any) -> bool:
    """Whether the raw files give the same answer: the same items (in order, for a ranking), the same count, yes or no,
    and a rate or a sum of miles to within one part in a million."""
    kind = gold["kind"]
    if kind == "unanswerable":
        return gold["covered"] == 0 and second == 0
    if kind == "ambiguous":
        return bool(second == gold["candidates"])
    if kind in ("list", "ranking"):
        return bool(gold["items"]) and list(second) == gold["items"]
    if isinstance(gold["value"], float):
        return abs(second - gold["value"]) <= 1e-6 * abs(gold["value"])
    return second is not None and second == gold["value"]


def draft(driver: Any, second: Callable[[str, dict[str, Any]], Any]
          ) -> tuple[list[FreshQuestion], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """The 40 questions, their gold answers and the candidates dropped because the two answers differ. `second` gives a
    gold query's answer another way."""
    drafter = Drafter(driver, qa.load_questions())
    questions: list[FreshQuestion] = []
    gold: dict[str, dict[str, Any]] = {}
    dropped: list[dict[str, Any]] = []
    numbers: dict[str, int] = {}
    for label, wanted, pool, make in drafter.plan():
        kept = 0
        for entry in drafter.order(pool, label):
            if kept == wanted:
                break
            q = make(numbers.get(label.split("-")[0], 0), entry)  # the number so far picks the wording
            subjects = drafter.subjects(q.type, q.params) if q else []
            if q is None or (q.type != "unanswerable" and drafter.used & set(subjects)):
                continue
            answer, other = gold_answer(driver, q), second(q.query, q.params)
            if not agree(answer, other):
                dropped.append({"draw": label, "question": q.question, "gold query": shown(answer),
                                "raw files": shown({**answer, **_as_gold(answer, other)})})
                continue
            drafter.used |= set(subjects)
            kept += 1
            numbers[q.type] = numbers.get(q.type, 0) + 1
            q.id = f"fresh-{q.type}-{numbers[q.type]}"
            questions.append(q)
            gold[q.id] = answer
        if kept < wanted:
            raise RuntimeError(f"{label}: only {kept} of {wanted} questions could be drafted")
    return questions, gold, dropped


def _as_gold(gold: Mapping[str, Any], second: Any) -> dict[str, Any]:
    if gold["kind"] in ("list", "ranking"):
        return {"items": second}
    return {"candidates" if gold["kind"] == "ambiguous" else "covered" if gold["kind"] == "unanswerable" else "value": second}


def shown(gold: Mapping[str, Any]) -> str:
    """A gold answer as a person reads it."""
    kind = gold["kind"]
    if kind == "unanswerable":
        return f"Can't be answered. {gold['reason']}"
    if kind == "ambiguous":
        each = "; ".join(f"operator {operator}: {count}" for operator, count in gold["candidates"].items())
        return f"Ambiguous: {len(gold['candidates'])} operators have this name. {each}"
    if kind in ("list", "ranking"):
        return (", " if kind == "list" else " > ").join(gold["items"])
    if kind == "yes_no":
        return "yes" if gold["value"] else "no"
    return f"{gold['value']:.{gold['places']}f}" if "places" in gold else str(gold["value"])


# --- the files ---

SECOND_WAY = {
    "cq1": "Section numbers read with a pattern from the text of 49 CFR Parts 191, 192 and 195 (eCFR XML).",
    "cq2": "PHMSA's own SIGNIFICANT flag in the incident file, and its definition worked out from the row's casualties, cost, "
           "barrels, fire and explosion. All three agree.",
    "cq3": "Counted from the enforcement file's Report_Number and Cited_Regulations, with causes from the incident files.",
    "cq4": "Incidents counted in the incident files; mile-years summed from the 16 yearly annual-report workbooks.",
    "cq4-manufacturer-count.cypher": "Counted in the incident files, with the reviewed table of maker spellings "
                                     "(data/lookups/manufacturers.csv).",
    "cq5": "Cause shares and the network of similar operators rebuilt in Python from the incident files, then Louvain run "
           "again on that network in Neo4j GDS. The saved communities aren't read. Not fully raw: Louvain is the same library.",
    "cq6": "Cause and violation shares rebuilt in Python from the incident and enforcement files, then the embedding run again "
           "in Neo4j GDS and compared in Python. The saved links aren't read. Not fully raw: the embedding is the same "
           "library, with the same seed.",
    "cq7": "The CAUSE_DETAILS cell of the incident's row in the incident file.",
    "cq8": "Risk scores worked out again in Python from the incident files and the annual-report workbooks. Only the "
           "model's fitted weights are taken from the build.",
    "join": "The same three conditions applied in Python to the raw incident, annual-report, enforcement and eCFR files.",
    "no-incidents-in-year.cypher": "Neither raw incident file has a row dated in that year.",
    "no-distribution-incidents.cypher": "No row of either raw incident file is on a gas distribution system.",
    "ambiguous": "Every operator ID whose latest filing (incident, annual report or enforcement case) has this exact name, and "
                 "each one's count in the raw file.",
}


def how(q: FreshQuestion) -> str:
    params = ", ".join(f"{key}={str(value).split('/id/cause/')[-1]}" for key, value in q.params.items() if value is not None)
    return f"Gold query {q.query}" + (f" ({params})" if params else "") + ". Checked: " + SECOND_WAY.get(
        q.query, SECOND_WAY.get(q.type, ""))


def _write_csv(path: Path, columns: list[str], rows: Iterable[Mapping[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as file:  # the mark tells Excel the text is UTF-8
        writer = csv.DictWriter(file, columns)
        writer.writeheader()
        writer.writerows(rows)


def write(folder: Path, driver: Any, questions: list[FreshQuestion], gold: Mapping[str, Any],
          dropped: list[dict[str, Any]]) -> None:
    now = qa.current_state(driver)
    (folder / "questions.jsonl").write_text("".join(q.model_dump_json() + "\n" for q in questions))
    (folder / "gold.json").write_text(json.dumps(
        {"build": now["build"], "neo4j": {"build": now["build"], "loaded_at": now["loaded_at"]},
         "checksums": now["checksums"], "seed": SEED, "questions": gold}, indent=1, sort_keys=True) + "\n")
    _write_csv(folder / "review.csv", ["id", "set", "question", "answer", "how it was computed", "keep/fix/drop"],
               [{"id": q.id, "set": q.set, "question": q.question, "answer": shown(gold[q.id]),
                 "how it was computed": how(q), "keep/fix/drop": ""} for q in questions])
    _write_csv(folder / "dropped.csv", ["draw", "question", "gold query", "raw files"], dropped)


def main() -> None:
    import neo4j

    from phmsa_kg.evaluation.fresh_raw import Answers, Raw

    uri, user, password = config.neo4j_settings()
    parser = argparse.ArgumentParser(description="Draft the fresh questions of test 6, with their gold answers.")
    parser.add_argument("--uri", default=uri, help="the Neo4j that holds the pinned build")
    parser.add_argument("--cache", type=Path, default=config.cache_dir() / "fresh-raw", help="where the raw columns are kept")
    parser.add_argument("--out", type=Path, default=DIR)
    options = parser.parse_args()
    review = options.out / "review.csv"
    if review.exists():
        with review.open(newline="", encoding="utf-8-sig") as file:
            if any(row["keep/fix/drop"].strip() for row in csv.DictReader(file)):
                raise SystemExit(f"{review} has review marks, so nothing was drafted again.")
    with neo4j.GraphDatabase.driver(options.uri, auth=(user, password)) as driver:
        qa.check_pinned(driver, json.loads(qa.GOLD_FILE.read_text()))
        questions, gold, dropped = draft(driver, Answers(Raw(options.cache), driver).answer)
        write(options.out, driver, questions, gold, dropped)
    print(f"{len(questions)} questions, {len(dropped)} candidates dropped because the two answers differ")


if __name__ == "__main__":
    main()
