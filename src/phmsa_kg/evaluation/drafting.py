"""Draft test 6's 80 questions from templates over the gold queries. No model writes them: each template picks its
parameters from the database with a fixed seed, so the same build gives the same questions.

Questions name companies (operators, with their IDs) and rule sections, never a person, and say nothing of PHMSA's own
significance flag. Every question is drafted with `review: pending` for the maintainer's keep, fix or drop.
"""

from __future__ import annotations

import random
import re
from typing import Any

from phmsa_kg.analytics.graph import AS_OF_LATEST
from phmsa_kg.analytics.units import FIRST_YEAR, LATEST_YEAR
from phmsa_kg.evaluation.qa import QUERIES_DIR, GoldQuery, Question, _rows

SEED = 20261115
SYSTEMS = {"hl": "hazardous liquid", "gt": "gas transmission and gathering"}
# An operator is named only when its name reads as a company: sole proprietors may carry a person's name.
COMPANY = re.compile(r"\b(?:LLC|L\.L\.C|INC|CORP|CORPORATION|COMPANY|CO|LP|L\.P|LTD|LIMITED|PARTNERS|PIPELINE|"
                     r"PIPE LINE|ENERGY|GAS|OIL|TRANSMISSION|PETROLEUM|PRODUCTS|MIDSTREAM|TERMINAL|TERMINALS|"
                     r"UTILITIES|UTILITY|AUTHORITY|COOPERATIVE|ELECTRIC|WATER|CITY OF|PIPELINES)\b")
RATE_PLACES = 3
DECADES = ["pre-1940", "1940s", "1950s", "1960s", "1970s", "1980s", "1990s", "2000s", "2010s", "2020s"]


def pick(candidates: list[Any], n: int, label: str, seed: int = SEED) -> list[Any]:
    """`n` of `candidates` (sorted by the caller), chosen by `seed` and `label`, so each template draws on its own."""
    return random.Random(f"{seed}/{label}").sample(candidates, n)


def _text(name: str) -> str:
    return (QUERIES_DIR / name).read_text()


def _is_company(name: str | None) -> bool:
    return bool(name and COMPANY.search(name.upper()))


def clear_at(values: list[Any], k: int) -> bool:
    """True when the k-th and (k+1)-th of `values` (best first) differ, so the top k of a ranking is well defined. A
    ranking is only drafted where its edge is clear."""
    return len(values) > k and values[k - 1] != values[k]


def _q(cq: int, question: str, kind: str, query: str, evidence: str | None = None, places: int | None = None,
       **params: Any) -> dict[str, Any]:
    return {"cq": cq, "question": question, "kind": kind, "query": query, "params": params, "evidence": evidence,
            "places": places}


def cq1(driver: Any) -> list[dict[str, Any]]:
    sources = [r["n"] for r in _rows(driver, "MATCH (s:Section {part: 195, subpart: 'H'})-[:REFERS_TO]->(:Section) "
                                             "RETURN DISTINCT s.number AS n ORDER BY n")]
    targets = [r["n"] for r in _rows(driver, "MATCH (:Section {part: 195, subpart: 'H'})-[:REFERS_TO]->(t:Section) "
                                             "RETURN DISTINCT t.number AS n ORDER BY n")]
    out = [_q(1, "Which sections make up Subpart H of 49 CFR Part 195, the corrosion control rules? Answer with the "
                 "section numbers.", "list", "cq1-subpart-h.cypher")]
    out += [_q(1, f"Which sections does 49 CFR {s} refer to? Answer with the section numbers.", "list",
               "cq1-refers-to.cypher", section=s) for s in pick(sources, 5, "cq1-refers")]
    out += [_q(1, f"Which sections of Subpart H of 49 CFR Part 195 refer to 49 CFR {t}? Answer with the section "
                  "numbers.", "list", "cq1-referred-by.cypher", section=t) for t in pick(targets, 4, "cq1-by")]
    return out


def cq2(driver: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for flag in (True, False):
        rows = [r for r in _rows(driver, "MATCH (i:Incident)-[:REPORTED_BY]->(o:Operator) WHERE i.significant = $flag "
                                         "AND i.state IS NOT NULL RETURN i.system AS system, i.report_number AS report, "
                                         "o.name AS operator, toString(i.date) AS date, i.state AS state "
                                         "ORDER BY system, report", {"flag": flag}) if _is_company(r["operator"])]
        for r in pick(rows, 5, f"cq2-{flag}"):
            out.append(_q(2, f"Was the {SYSTEMS[r['system']]} incident {r['report']}, reported by {r['operator']} "
                             f"for {r['date']} in {r['state']}, a significant incident under PHMSA's definition? "
                             "Answer yes or no.", "yes_no", "cq2-significant.cypher",
                          system=r["system"], report=r["report"]))
    return sorted(out, key=lambda q: random.Random(f"{SEED}/cq2-order/{q['params']['report']}").random())


def cq3(driver: Any) -> list[dict[str, Any]]:
    pairs = []
    for c in _rows(driver, "MATCH (c:Cause) OPTIONAL MATCH (c)-[:BROADER]->(p:Cause) RETURN c.iri AS iri, "
                           "c.label AS label, p.label AS parent ORDER BY iri"):
        rows = _rows(driver, _text("cq3-sections-all.cypher"), {"cause": c["iri"], "as_of": AS_OF_LATEST.isoformat()})
        for k in (3, 5):
            if len(rows) > k and rows[k - 1]["count"] > rows[k]["count"]:  # no tie at the edge of the top k
                pairs.append((c, k))
    out = []
    for c, k in pick(pairs, 10, "cq3"):
        name = c["label"] + (f" (under {c['parent']})" if c["parent"] else "")
        out.append(_q(3, f"Which {k} rule sections are cited most often in the alleged violations of enforcement cases "
                         f"that name incidents with the cause {name}? Rank them, most cited first, as section "
                         "numbers.", "ranking", "cq3-sections.cypher", cause=c["iri"], k=k,
                      as_of=AS_OF_LATEST.isoformat()))
    return out


def _cq4_params(system: str, state: str | None, **extra: Any) -> dict[str, Any]:
    return {"system": system, "state": state, "first_year": FIRST_YEAR, "last_year": LATEST_YEAR, "as_of": None,
            "cause": None, **extra}


def cq4(driver: Any) -> list[dict[str, Any]]:
    span = f"{FIRST_YEAR} to {LATEST_YEAR}"
    decades = []
    for system in SYSTEMS:
        for state in (None, "TX", "LA", "OK"):
            for r in _rows(driver, _text("cq4-decade-all.cypher"), _cq4_params(system, state)):
                if r["incidents"] >= 10 and r["mile_years"] > 0:
                    decades.append((system, state, r["decade"]))
    chosen = pick(decades, 4, "cq4-decade")

    def where(state: str | None) -> str:
        return f"in {state}" if state else "nationally"

    out = [_q(4, f"What was the rate of onshore line-pipe incidents per 1,000 mile-years {where(s)}, {span}, for "
                 f"{SYSTEMS[sy]} pipe installed in the {d}? Answer with the rate to three decimal places.", "number",
              "cq4-decade-rate.cypher", places=RATE_PLACES, **_cq4_params(sy, s, decade=d)) for sy, s, d in chosen[:3]]
    sy, s, d = chosen[3]
    out.append(_q(4, f"How many onshore line-pipe incidents {where(s)}, {span}, involved {SYSTEMS[sy]} pipe installed "
                     f"in the {d}? Answer with the count.", "number", "cq4-decade-count.cypher",
                  **_cq4_params(sy, s, decade=d)))
    materials = []
    for system in SYSTEMS:
        for r in _rows(driver, _text("cq4-material-all.cypher"), _cq4_params(system, None)):
            if r["incidents"] >= 10 and r["mile_years"]:
                materials.append((system, r["material"]))
    out += [_q(4, f"What was the rate of onshore line-pipe incidents per 1,000 mile-years, {span}, for {SYSTEMS[sy]} "
                  f"pipe of material group {m} (steel, plastic or other)? Answer with the rate to three decimal places.",
               "number", "cq4-material-rate.cypher", places=RATE_PLACES, **_cq4_params(sy, None, material=m))
            for sy, m in pick(materials, 2, "cq4-material")]
    tops, counts = [], []
    for system in SYSTEMS:
        rows = _rows(driver, _text("cq4-manufacturer-top.cypher"), _cq4_params(system, None, k=12))
        for k in (3, 5):
            if len(rows) > k and rows[k - 1]["incidents"] > rows[k]["incidents"]:
                tops.append((system, k))
        counts += [(system, r["item"]) for r in rows if r["incidents"] >= 10]
    out += [_q(4, f"Which {k} pipe manufacturers appear most often in {SYSTEMS[sy]} onshore line-pipe incidents, "
                  f"{span}? Rank them, most incidents first, by name.", "ranking", "cq4-manufacturer-top.cypher",
               **_cq4_params(sy, None, k=k)) for sy, k in pick(tops, 2, "cq4-top")]
    out += [_q(4, f"How many {SYSTEMS[sy]} onshore line-pipe incidents, {span}, name {m} as the pipe's manufacturer? "
                  "Answer with the count.", "number", "cq4-manufacturer-count.cypher", **_cq4_params(sy, None,
                                                                                                    manufacturer=m))
            for sy, m in pick(counts, 2, "cq4-count")]
    return out


def _communities(driver: Any) -> list[dict[str, Any]]:
    return _rows(driver, "MATCH (c:Community)<-[:IN_COMMUNITY]-(o:Operator) WITH c, o ORDER BY o.operator_id "
                         "RETURN c.system AS system, c.iri AS iri, c.size AS size, "
                         "collect({id: o.operator_id, name: o.name}) AS members ORDER BY iri")


def cq5(driver: Any) -> list[dict[str, Any]]:
    small = [c for c in _communities(driver) if 3 <= c["size"] <= 20]
    people = [(c["system"], m) for c in small for m in c["members"] if _is_company(m["name"])]
    where = {"hl": "hazardous liquid", "gt": "gas transmission"}
    out = []
    for system, m in pick(people, 4, "cq5-list"):
        out.append(_q(5, f"Which other {where[system]} operators are in the same failure-cause community as "
                         f"{m['name']} (operator ID {m['id']})? Answer with their operator IDs.", "list",
                      "cq5-members.cypher", operator=m["id"], system=system))
    for system, m in pick(people, 2, "cq5-size"):
        out.append(_q(5, f"How many {where[system]} operators, {m['name']} (operator ID {m['id']}) included, are in "
                         "its failure-cause community? Answer with the count.", "number", "cq5-size.cypher",
                      operator=m["id"], system=system))
    for want_same in (True, False):
        pairs = []
        for system, a in people:
            mine = [c for c in small if c["system"] == system and any(x["id"] == a["id"] for x in c["members"])]
            theirs = [c for c in small if c["system"] == system and c not in mine]
            pool = [m for c in (mine if want_same else theirs) for m in c["members"]
                    if m["id"] != a["id"] and _is_company(m["name"])]
            pairs += [(system, a, m) for m in pool]
        for system, a, b in pick(pairs, 2, f"cq5-{want_same}"):
            out.append(_q(5, f"Are {a['name']} (operator ID {a['id']}) and {b['name']} (operator ID {b['id']}) in the "
                             f"same {where[system]} failure-cause community? Answer yes or no.", "yes_no",
                          "cq5-same.cypher", a=a["id"], b=b["id"], system=system))
    return out


def cq6(driver: Any) -> list[dict[str, Any]]:
    ops = [r for r in _rows(driver, "MATCH (a:Operator)-[:SIMILAR_TO]->(:Operator) RETURN DISTINCT a.operator_id AS id, "
                                    "a.name AS name ORDER BY id") if _is_company(r["name"])]
    scores = {r["id"]: r["scores"] for r in _rows(
        driver, "MATCH (a:Operator)-[any:SIMILAR_TO]->(:Operator) WITH a, max(any.as_of) AS latest "
                "MATCH (a)-[r:SIMILAR_TO {as_of: latest}]->(:Operator) WITH a, r ORDER BY r.rank "
                "RETURN a.operator_id AS id, collect(r.score) AS scores")}
    ranked = [(a, k) for a in ops for k in (3, 5) if clear_at(scores.get(a["id"], []), k)]
    out = []
    for a, k in pick(ranked, 6, "cq6-rank"):
        out.append(_q(6, f"Which {k} operators are the closest look-alikes of {a['name']} (operator ID {a['id']}), by "
                         "failure-cause profile and penalties? Rank them, closest first, by operator ID.", "ranking",
                      "cq6-lookalikes.cypher", operator=a["id"], k=k))
    for want in (True, False):
        for a in pick(ops, 2, f"cq6-{want}"):
            near = [r["b"] for r in _rows(driver, "MATCH (:Operator {operator_id: $a})-[r:SIMILAR_TO]->(b:Operator) "
                                                  "WHERE r.rank <= 5 RETURN b.operator_id AS b ORDER BY r.rank",
                                          {"a": a["id"]})]
            pool = [o for o in ops if o["id"] != a["id"] and (o["id"] in near) == want]
            b = pick(sorted(pool, key=lambda o: o["id"]), 1, f"cq6-b/{a['id']}/{want}")[0]
            out.append(_q(6, f"Is {b['name']} (operator ID {b['id']}) among the 5 closest look-alikes of {a['name']} "
                             f"(operator ID {a['id']}), by failure-cause profile and penalties? Answer yes or no.",
                          "yes_no", "cq6-among.cypher", a=a["id"], b=b["id"], k=5))
    return out


def cq7(driver: Any) -> list[dict[str, Any]]:
    rows = [r for r in _rows(driver, "MATCH (i:Incident)-[:REPORTED_BY]->(o:Operator) "
                                     "MATCH (i)-[:HAS_NARRATIVE]->(n:NarrativeChunk) WITH i, o, count(n) AS chunks "
                                     "WHERE chunks <= 3 RETURN i.system AS system, i.report_number AS report, "
                                     "o.name AS operator, toString(i.date) AS date ORDER BY system, report")
            if _is_company(r["operator"])]
    return [_q(7, f"What specific cause is coded for the {SYSTEMS[r['system']]} incident {r['report']}, reported by "
                  f"{r['operator']} for {r['date']}? Answer with the one specific cause label PHMSA coded (the "
                  "sub-cause, not its broader cause category), and cite the narrative chunks that support it as "
                  "evidence.", "list", "cq7-cause.cypher", evidence="cq7-chunks.cypher",
               system=r["system"], report=r["report"]) for r in pick(rows, 10, "cq7")]


def cq8(driver: Any) -> list[dict[str, Any]]:
    units = _rows(driver, "MATCH (any:RiskAssessment) WITH any.state AS state, any.system AS system, "
                          "max(any.as_of) AS latest MATCH (a:RiskAssessment {state: state, system: system, "
                          "as_of: latest}) WITH state, system, a ORDER BY a.rank WITH state, system, "
                          "collect(a.score) AS scores WHERE size(scores) >= 11 RETURN state, system, scores "
                          "ORDER BY state, system")
    ranked = [(u, k) for u in units for k in (3, 5, 10) if clear_at(u["scores"], k)]
    return [_q(8, f"Rank the top {k} {SYSTEMS[u['system']]} operators in {u['state']} for inspection next quarter. "
                  "Answer with their operator IDs, highest risk first.", "ranking", "cq8-ranking.cypher",
               state=u["state"], system=u["system"], k=k) for u, k in pick(ranked, 10, "cq8")]


def draft_questions(driver: Any) -> list[Question]:
    """The 80 questions, ten for each CQ, with IDs cq1-01 to cq8-10, all pending review."""
    out = []
    for cq, make in enumerate((cq1, cq2, cq3, cq4, cq5, cq6, cq7, cq8), start=1):
        drafted = make(driver)
        if len(drafted) != 10:
            raise ValueError(f"CQ{cq} drafted {len(drafted)} questions, not 10")
        out += [Question(id=f"cq{cq}-{n:02d}", cq=cq, question=d["question"], kind=d["kind"],
                         gold=GoldQuery(query=d["query"], params=d["params"], evidence=d["evidence"],
                                        places=d["places"])) for n, d in enumerate(drafted, 1)]
    return out
