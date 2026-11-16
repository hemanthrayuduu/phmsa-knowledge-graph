"""Check a build's answers against the raw files, without the pipeline's code.

Four checks: the significance rule against PHMSA's own flag for every incident; CQ1 against the regulation's XML; CQ3
three ways (pandas over the raw files, SPARQL over the build's graphs, and Cypher over Neo4j); and Neo4j's node and
relationship counts against the build's facts. Only `phmsa_kg.config` is imported from the package, so a bug in a
reader, the RDF mapping or the loader can't hide behind the same code here.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pandas as pd
from defusedxml import ElementTree
from pydantic import BaseModel
from rdflib import RDF, Graph, URIRef

from phmsa_kg import config

GRAPHS = ("phmsa-incidents", "phmsa-enforcement", "ecfr", "vocabularies", "derived")  # what the questions read
INCIDENT = config.ID + "incident/"
CORROSION = config.ID + "cause/corrosion-failure"
CORROSION_CAUSE = "CORROSION FAILURE"  # the CAUSE column's value
REPORT = re.compile(r"(.+?) - (\d{8})")  # an incident in a case's Report_Number: `Hazardous Liquid - 20100181`
SYSTEMS = {"Hazardous Liquid": "hl", "Gas Transmission and Gathering": "gt"}
CITED = re.compile(r"§?\s*(\d{2,3}\.\d+[a-z]?)")  # the section a citation starts with: `195.452(h)(2)` gives 195.452
# A section number in running text, standing alone: not part of a longer number such as 10.1.1.3 or 79.49m3.
NUMBER = re.compile(r"(?<![\w.])(\d{2,3}\.\d+[a-z]?)(?![\w.]?\d)")
UNIT = re.compile(r"\s?(?:mm|cm|m|km|in|ft|kPa|MPa|psi)\b")  # after a measurement such as 114.3 mm: not a reference
SECTION_NUMBER = re.compile(r"\d{2,3}\.\d+[a-z]?")
PROJECT = "phmsa-kg"  # the Build marker's project
NODES = {  # Neo4j label: the facts.json list its nodes come from
    "Operator": "operators", "Manufacturer": "manufacturers", "Cause": "causes", "ViolationCategory": "categories",
    "Incident": "incidents", "EnforcementCase": "cases", "Section": "sections", "Mileage": "mileage",
    "MaterialMileage": "material_mileage", "FinalOrder": "final_orders"}
LABELS = {*NODES, "AllegedViolation"}  # its nodes come from each case's violations


class Check(BaseModel):
    name: str
    passed: bool
    detail: str


def _raw(raw_dir: Path, path: Path) -> Path:
    """Where a snapshot file the config names sits under `raw_dir`."""
    return Path(raw_dir) / path.relative_to(config.RAW_DIR)


def _short(iri: str) -> str:
    return iri.removeprefix(INCIDENT)


def _some(items: Iterable[str], limit: int = 5) -> str:
    items = sorted(items)
    return ", ".join(items[:limit]) + (f" and {len(items) - limit} more" if len(items) > limit else "")


def _select(graph: Graph, cq: str) -> list[dict]:
    """A competency question's SPARQL file run over `graph`: rows keyed by variable, with literals as Python values."""
    result: Any = graph.query((config.QUERIES_DIR / f"{cq}.sparql").read_text())
    return [{str(var): (row[var].toPython() if row[var] is not None else None) for var in result.vars}
            for row in result]


def _text(element) -> str:
    return re.sub(r"\s+", " ", "".join(element.itertext())).strip() if element is not None else ""


def read_incidents(raw_dir: Path, operators: set[int] | None) -> pd.DataFrame:
    """Every incident row of both raw files (of the operators, when given), with its IRI, cause and SIGNIFICANT."""
    frames = []
    for file, (path, sheet) in config.INCIDENT_FILES.items():
        rows = pd.read_excel(_raw(raw_dir, path), sheet_name=sheet, dtype=str,
                             usecols=["REPORT_NUMBER", "OPERATOR_ID", "CAUSE", "SIGNIFICANT"])
        rows["iri"] = INCIDENT + file + "/" + rows.REPORT_NUMBER.str.strip()
        frames.append(rows)
    incidents = pd.concat(frames, ignore_index=True)
    if operators is not None:
        incidents = incidents[pd.to_numeric(incidents.OPERATOR_ID, errors="coerce").isin(operators)]
    return incidents


def check_significance(graph: Graph, incidents: pd.DataFrame) -> Check:
    """The rule's answer (an incident is significant when the derived graph gives it a reason) against SIGNIFICANT,
    for every incident row of both raw files. Each row must be in the build, and the build must hold no other."""
    flag = {iri: str(value).strip().upper() == "YES" for iri, value in zip(incidents.iri, incidents.SIGNIFICANT)}
    built = {str(s) for s in graph.subjects(RDF.type, URIRef(config.ONT + "Incident"))}
    significant = {str(s) for s in graph.subjects(URIRef(config.ONT + "significanceReason"), None)}
    missing, extra = set(flag) - built, built - set(flag)
    disagree = {iri for iri, yes in flag.items() if iri in built and (iri in significant) != yes}
    problems = [f"{len(missing)} not in the build ({_some(map(_short, missing))})" if missing else "",
                f"{len(extra)} in the build but not in the raw files ({_some(map(_short, extra))})" if extra else "",
                f"the rule disagrees on {len(disagree)} ({_some(map(_short, disagree))})" if disagree else ""]
    problems = [p for p in problems if p] or ([] if flag else ["no incidents in the raw files"])  # never 0 of 0
    agree = len(flag) - len(missing) - len(disagree)
    return Check(name="significance", passed=not problems,
                 detail=f"the rule agrees with SIGNIFICANT on {agree} of the {len(flag)} incidents in both raw files"
                        + ("; " + "; ".join(problems) if problems else ""))


def check_cq1(graph: Graph, raw_dir: Path) -> Check:
    """CQ1's sections (Part 195, Subpart H) and their cross-references against the regulation's XML, read with a
    plain section-number regex. A number followed by a unit, such as 114.3 mm, is a measurement, not a reference."""
    built = {(row["number"], row["refers_to"]) for row in _select(graph, "cq1")}
    expected: set[tuple[str, str | None]] = set()
    measurements = 0
    root = ElementTree.parse(_raw(raw_dir, config.ECFR_DIR) / "part-195.xml").getroot()
    for subpart in root.iter("DIV6"):
        if subpart.get("N") != "H":
            continue
        for section in subpart.iter("DIV8"):
            number = section.get("N") or ""
            if "[Reserved]" in _text(section.find("HEAD")):
                continue
            text = " ".join(_text(child) for child in section if child.tag not in ("HEAD", "CITA"))
            refs = set()
            for found in NUMBER.finditer(text):
                if UNIT.match(text, found.end()):
                    measurements += 1
                elif found.group(1) != number:
                    refs.add(found.group(1))
            expected |= {(number, ref) for ref in refs} or {(number, None)}

    def pairs(found: set[tuple[str, str | None]]) -> str:
        return _some(f"{number} → {ref or 'nothing'}" for number, ref in found)

    sections = {number for number, _ in expected}
    problems = [f"only in the XML: {pairs(expected - built)}" if expected - built else "",
                f"only in the build: {pairs(built - expected)}" if built - expected else ""]
    problems = [p for p in problems if p] or ([] if expected else ["the XML gave no sections"])  # never empty = empty
    return Check(name="CQ1", passed=not problems,
                 detail=f"{len(sections)} sections and {sum(ref is not None for _, ref in expected)} cross-references "
                        f"as in the XML ({measurements} measurements left out)"
                        + ("; " + "; ".join(problems) if problems else ""))


def known_sections(raw_dir: Path) -> set[str]:
    """Every section a citation can link to: those with text in Parts 191, 192 and 195, and every section the eCFR
    outline lists, both without the reserved ones."""
    numbers = set()
    for path in (config.ECFR_191_FILE, config.ECFR_DIR / "part-192.xml", config.ECFR_DIR / "part-195.xml"):
        for section in ElementTree.parse(_raw(raw_dir, path)).getroot().iter("DIV8"):
            number = section.get("N") or ""
            if SECTION_NUMBER.fullmatch(number) and "[Reserved]" not in _text(section.find("HEAD")):
                numbers.add(number)
    nodes = [json.loads(_raw(raw_dir, config.TOC_FILE).read_text())]
    while nodes:
        node = nodes.pop()
        if node.get("type") == "section" and not node.get("reserved"):
            numbers.add(node["identifier"])
        nodes += node.get("children") or []
    return numbers


def cq3_from_raw(raw_dir: Path, incidents: pd.DataFrame, operators: set[int] | None) -> list[tuple[str, int]]:
    """CQ3 with pandas: for the cases that name a corrosion incident, the distinct citations of each section, most
    cited first."""
    corrosion = set(incidents.iri[incidents.CAUSE.str.strip() == CORROSION_CAUSE])
    cases = pd.read_csv(_raw(raw_dir, config.ENFORCEMENT_FILE), sep="\t", dtype=str, keep_default_na=False,
                        encoding="latin-1")
    cases = cases.apply(lambda column: column.str.strip())
    cases = cases[(cases.Operator_ID != "") & (cases.Opened_Date != "")]
    for column in ("Opened_Date", "Closed_Date", "Final_Order_Date"):  # the build sets aside a case with a bad date
        cases = cases[(cases[column] == "") | pd.to_datetime(cases[column], format="%m/%d/%y", errors="coerce").notna()]
    for column in ("Proposed_Penalties", "Assessed_Penalties"):  # or a penalty it can't read
        money = cases[column].str.replace("$", "", regex=False).str.replace(",", "", regex=False).str.strip()
        cases = cases[(money == "") | pd.to_numeric(money, errors="coerce").notna()]
    if operators is not None:
        cases = cases[pd.to_numeric(cases.Operator_ID, errors="coerce").isin(operators)]
    known = known_sections(raw_dir)
    citations: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for cpf, reports, cited in zip(cases.CPF_Number, cases.Report_Number, cases.Cited_Regulations):
        named = {INCIDENT + SYSTEMS[m.group(1)] + "/" + m.group(2)
                 for item in reports.split(",") if (m := REPORT.fullmatch(item.strip())) and m.group(1) in SYSTEMS}
        if not named & corrosion:
            continue
        for token in {token.strip() for token in cited.split(",") if token.strip()}:
            section = CITED.match(token)
            if section and section.group(1) in known:
                citations[section.group(1)].add((cpf, token))
    return sorted(((number, len(found)) for number, found in citations.items()), key=lambda row: (-row[1], row[0]))


def cq3_from_neo4j(driver) -> list[tuple[str, int]]:
    query = (config.QUERIES_DIR / "cq3.cypher").read_text()
    with driver.session() as session:
        rows = session.execute_read(lambda tx: [record.data() for record in tx.run(query, corrosion=CORROSION)])
    return [(row["number"], row["count"]) for row in rows]


def check_cq3(graph: Graph, raw_dir: Path, incidents: pd.DataFrame, operators: set[int] | None,
              driver=None) -> Check:
    """The same CQ3 rows, in the same order, from pandas over the raw files, SPARQL over the build's graphs and, with a
    driver, Cypher over Neo4j."""
    expected = cq3_from_raw(raw_dir, incidents, operators)
    answers = {"SPARQL": [(row["number"], row["count"]) for row in _select(graph, "cq3")]}
    if driver is not None:
        answers["Cypher"] = cq3_from_neo4j(driver)
    top = f"{expected[0][0]} with {expected[0][1]}" if expected else "none"
    return Check(name="CQ3", passed=bool(expected) and all(rows == expected for rows in answers.values()),
                 detail=f"pandas over the raw files gives {len(expected)} sections (the most cited: {top})"
                        + "".join(f"; {store} gives the same rows" if rows == expected
                                  else f"; {store} differs (its first rows: {rows[:3]}; pandas: {expected[:3]})"
                                  for store, rows in answers.items()))


def expected_counts(facts: dict) -> dict[str, int]:
    """Each Neo4j label's node count and each relationship type's count of distinct pairs, from facts.json."""
    counts = {label: len({item["iri"] for item in facts.get(key, [])}) for label, key in NODES.items()}
    violations = [v for case in facts["cases"] for v in case["violations"]]
    counts["AllegedViolation"] = len({v["iri"] for v in violations})
    section = {s["number"]: s["iri"] for s in facts["sections"]}
    pairs: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for i in facts["incidents"]:
        pairs["REPORTED_BY"].add((i["iri"], i["operator_iri"]))
        pairs["HAS_CAUSE"].add((i["iri"], i["cause_iri"]))
        if i.get("mileage_unit_iri"):
            pairs["IN_UNIT"].add((i["iri"], i["mileage_unit_iri"]))
        if i.get("manufacturer_iri"):
            pairs["MANUFACTURED_BY"].add((i["iri"], i["manufacturer_iri"]))
    for c in facts["causes"]:
        if c.get("broader_iri"):
            pairs["BROADER"].add((c["iri"], c["broader_iri"]))
    for case in facts["cases"]:
        pairs["AGAINST"].add((case["iri"], case["operator_iri"]))
        pairs["NAMES"] |= {(case["iri"], incident) for incident in case["names"]}
        pairs["ALLEGES"] |= {(case["iri"], v["iri"]) for v in case["violations"]}
    for v in violations:
        if v.get("section_number") in section:
            pairs["CITES"].add((v["iri"], section[v["section_number"]]))
        if v.get("category_iri"):
            pairs["IN_CATEGORY"].add((v["iri"], v["category_iri"]))
    for s in facts["sections"]:
        pairs["REFERS_TO"] |= {(s["iri"], section[number]) for number in s["refers_to"] if number in section}
    for order in facts.get("final_orders", []):
        pairs["FINAL_ORDER_OF"].add((order["iri"], order["case_iri"]))
    for m in facts["mileage"]:
        pairs["FOR_OPERATOR"].add((m["iri"], m["operator_iri"]))
    for m in facts["material_mileage"]:
        pairs["MATERIAL_FOR_OPERATOR"].add((m["iri"], m["operator_iri"]))
    kinds = ("REPORTED_BY", "HAS_CAUSE", "BROADER", "AGAINST", "NAMES", "ALLEGES", "CITES", "IN_CATEGORY", "REFERS_TO",
             "FOR_OPERATOR", "IN_UNIT", "MATERIAL_FOR_OPERATOR", "MANUFACTURED_BY", "FINAL_ORDER_OF")
    return counts | {kind: len(pairs[kind]) for kind in kinds}


def check_counts(build_dir: Path, build_id: str, driver) -> Check:
    """Neo4j holds this build, with each label's nodes and each relationship type's links as facts.json gives them."""
    expected = expected_counts(json.loads((Path(build_dir) / "facts.json").read_text()))
    def read(tx) -> tuple[list[dict], dict[str, int]]:
        marker = tx.run("MATCH (b:Build {project: $project}) RETURN b.id AS id", project=PROJECT).data()
        found = {}
        for name in expected:
            # a saved investigation's CITES links are work saved on top of the build, not the build's facts
            pattern = f"(n:{name})" if name in LABELS else f"(a)-[n:{name}]->() WHERE NOT a:Investigation"
            found[name] = tx.run(f"MATCH {pattern} RETURN count(n) AS c").single()["c"]
        return marker, found

    with driver.session() as session:  # a read transaction (D41)
        marker, found = session.execute_read(read)
    held = marker[0]["id"] if marker else None
    problems = [f"Neo4j holds build {held}, not {build_id}"] if held != build_id else []
    problems += [f"{name}: {count} in the build, {found[name]} in Neo4j" for name, count in expected.items()
                 if found[name] != count]
    return Check(name="counts", passed=not problems,
                 detail=f"{len(expected)} node and relationship counts"
                        + (": " + "; ".join(problems) if problems else ", each as in facts.json"))


def verify_build(build_dir: Path, raw_dir: Path, neo4j_driver=None) -> list[Check]:
    """Check the build in `build_dir` (its graphs/ and facts.json) against the raw files in `raw_dir`. The CQ3 check
    adds Cypher, and the counts check runs, only when a Neo4j driver is given."""
    build_dir = Path(build_dir)
    record = json.loads((build_dir / "build.json").read_text())
    operators = None if record["operators"] is None else {int(o) for o in record["operators"]}
    files = json.loads((build_dir / "graphs.json").read_text())
    graph = Graph()
    for name in GRAPHS:
        graph.parse(build_dir / files[name]["file"], format="nt")
    incidents = read_incidents(raw_dir, operators)
    checks = [check_significance(graph, incidents), check_cq1(graph, raw_dir),
              check_cq3(graph, raw_dir, incidents, operators, neo4j_driver)]
    if neo4j_driver is not None:
        checks.append(check_counts(build_dir, record["build_id"], neo4j_driver))
    return checks
