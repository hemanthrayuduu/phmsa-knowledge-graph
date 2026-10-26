"""Build the first slice: read the snapshot, build facts, apply the significance rules, pass the gate, write, load."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import neo4j
import yaml

from phmsa_kg import config
from phmsa_kg.cfr.parse import parse_part, stub_sections
from phmsa_kg.facts.models import FactSet, Operator
from phmsa_kg.facts.rdf import to_graph
from phmsa_kg.ingest.enforcement import read_cases
from phmsa_kg.ingest.incidents import read_incidents
from phmsa_kg.ingest.mileage import read_decade_mileage
from phmsa_kg.load.neo4j_loader import load, to_rows
from phmsa_kg.validate.gate import apply_rules, run_gate, significance


@dataclass
class BuildResult:
    build_id: str
    out_dir: Path
    counts: dict[str, int]
    neo4j_loaded: bool
    neo4j_message: str = ""


def _input(raw_dir: Path, default: Path) -> Path:
    return Path(raw_dir) / default.relative_to(config.RAW_DIR)


def build_facts(raw_dir: Path, operators: Iterable[int], quarantine: list[str] | None = None) -> FactSet:
    """Read every source for the operators. Rows a reader can't use are listed in `quarantine`."""
    operators = list(operators)
    incidents, ops, causes = read_incidents(_input(raw_dir, config.INCIDENT_FILE), operators, quarantine)
    cases, categories = read_cases(_input(raw_dir, config.ENFORCEMENT_FILE), operators, {i.iri for i in incidents},
                                   quarantine)
    mileage = read_decade_mileage(_input(raw_dir, config.ANNUAL_HL_DIR), operators, quarantine=quarantine)
    # An operator can have cases or mileage but no liquid incidents: every one referenced gets a node.
    known = {o.iri for o in ops}
    names = {c.operator_iri: c.operator_name for c in cases if c.operator_name}
    for iri in sorted({c.operator_iri for c in cases} | {m.operator_iri for m in mileage}):
        if iri not in known:
            ops.append(Operator(iri=iri, operator_id=int(iri.rsplit("/", 1)[1]), name=names.get(iri)))
    ecfr = _input(raw_dir, config.ECFR_DIR)
    sections = parse_part(ecfr / "part-192.xml") + parse_part(ecfr / "part-195.xml")
    parsed = {s.number for s in sections}
    wanted = {v.section_number for c in cases for v in c.violations if v.section_number}
    wanted |= {number for s in sections for number in s.refers_to}
    stubs = stub_sections(sorted(wanted - parsed), _input(raw_dir, config.TOC_FILE))
    return FactSet(operators=ops, causes=causes, categories=categories, incidents=incidents, cases=cases,
                   sections=sections + stubs, mileage=mileage)


def _load_neo4j(facts: FactSet, reasons: dict[str, list[str]]) -> tuple[bool, str]:
    uri, user, password = config.neo4j_settings()
    try:
        with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
            driver.verify_connectivity()
            with driver.session() as session:  # a full rebuild: the build owns this local database
                session.run("MATCH (n) DETACH DELETE n").consume()
            nodes, rels = to_rows(facts, reasons, yaml.safe_load(config.MAPPING_FILE.read_text()))
            counts = load(nodes, rels, driver)
        return True, f"loaded {sum(counts.values())} nodes"
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        return False, f"skipped ({exc})"


def build_slice(raw_dir: Path = config.RAW_DIR, build_dir: Path = config.BUILD_DIR,
                operators: Iterable[int] = config.SLICE_OPERATORS, load_neo4j: bool = True) -> BuildResult:
    quarantine: list[str] = []
    facts = build_facts(raw_dir, operators, quarantine)
    graph = apply_rules(to_graph(facts), config.RULES_FILE)
    report = run_gate(graph, config.SHAPES_FILE)  # raises GateFailed: nothing unvalidated is written or loaded

    build_id = "slice-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(build_dir) / build_id
    out_dir.mkdir(parents=True, exist_ok=True)
    graph.serialize(out_dir / "facts.ttl", format="turtle")
    (out_dir / "gate-report.txt").write_text(report)
    counts = {
        "operators": len(facts.operators),
        "incidents": len(facts.incidents),
        "cases": len(facts.cases),
        "alleged_violations": sum(len(c.violations) for c in facts.cases),
        "sections": sum(not s.stub for s in facts.sections),
        "stubs": sum(s.stub for s in facts.sections),
        "mileage": len(facts.mileage),
        "triples": len(graph),
        "quarantined": len(quarantine),
    }
    (out_dir / "counts.json").write_text(json.dumps(counts, indent=2))
    (out_dir / "quarantine.txt").write_text("".join(line + "\n" for line in quarantine))
    (Path(build_dir) / "latest.txt").write_text(build_id)

    loaded, message = _load_neo4j(facts, significance(graph)) if load_neo4j else (False, "skipped (--no-neo4j)")
    return BuildResult(build_id, out_dir, counts, loaded, message)
