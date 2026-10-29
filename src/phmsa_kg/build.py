"""Build the first slice: check the snapshot, build facts, apply the significance rules, pass the gate, write, load."""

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
from phmsa_kg.facts.models import Cause, FactSet, Incident, Operator
from phmsa_kg.facts.rdf import to_graph
from phmsa_kg.ingest.enforcement import read_cases
from phmsa_kg.ingest.incidents import read_incidents
from phmsa_kg.ingest.mileage import mileage_unit, read_decade_mileage
from phmsa_kg.load.neo4j_loader import ForeignDatabase, clear_database, load, mark_build, to_rows
from phmsa_kg.snapshot.verify import code_commit, verify_snapshot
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
    incidents: list[Incident] = []
    by_iri: dict[str, Operator] = {}
    cause_by_iri: dict[str, Cause] = {}
    for file in ("hl", "gt"):
        found, found_ops, found_causes = read_incidents(_input(raw_dir, config.INCIDENT_FILES[file][0]), file,
                                                        operators, quarantine)
        incidents += found
        for op in found_ops:  # an operator in both files keeps the first name found
            by_iri.setdefault(op.iri, op)
        for cause in found_causes:
            cause_by_iri.setdefault(cause.iri, cause)
    ops = sorted(by_iri.values(), key=lambda o: o.operator_id)
    causes = list(cause_by_iri.values())
    cases, categories = read_cases(_input(raw_dir, config.ENFORCEMENT_FILE), operators, {i.iri for i in incidents},
                                   quarantine)
    mileage = read_decade_mileage(operators, quarantine=quarantine, dirs=(_input(raw_dir, config.ANNUAL_HL_DIR),
                                                                          _input(raw_dir, config.ANNUAL_GT_DIR)))
    units = {m.iri for m in mileage}
    for incident in incidents:
        incident.mileage_unit_iri = mileage_unit(incident, units)
    # An operator can have cases or mileage but no incidents: every one referenced gets a node.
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


def _load_neo4j(facts: FactSet, reasons: dict[str, list[str]], build_id: str) -> tuple[bool, str]:
    """A full rebuild of the local Neo4j: clear it (only if it holds nothing but this project's data), then load."""
    uri, user, password = config.neo4j_settings()
    mapping = yaml.safe_load(config.MAPPING_FILE.read_text())
    errors = (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError)
    try:
        driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))
        driver.verify_connectivity()
    except errors as exc:
        return False, f"skipped: Neo4j isn't reachable ({exc})"
    with driver:
        try:
            clear_database(driver, mapping)
        except ForeignDatabase as exc:
            return False, f"skipped: {exc}"
        try:
            nodes, rels = to_rows(facts, reasons, mapping)
            counts = load(nodes, rels, driver, mapping)
            mark_build(driver, build_id)
        except errors as exc:
            return False, f"failed: Neo4j was cleared but the load didn't finish ({exc}); run make slice again"
    return True, f"loaded {sum(counts.values())} nodes"


def build_slice(data_dir: Path = config.DATA_DIR, build_dir: Path = config.BUILD_DIR,
                operators: Iterable[int] = config.SLICE_OPERATORS, load_neo4j: bool = True) -> BuildResult:
    started = datetime.now(UTC)
    snapshot = verify_snapshot(data_dir, config.BUILD_SOURCES)  # raises SnapshotMismatch: nothing is read unchecked
    commit = code_commit()
    operators = list(operators)  # build_facts and build.json both need them: an iterator would be used up by the first
    quarantine: list[str] = []
    facts = build_facts(Path(data_dir) / "raw", operators, quarantine)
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
    record = {"build_id": build_id, "snapshot": snapshot.tag, "code_commit": commit,
              "started": started.isoformat(timespec="seconds"),
              "finished": datetime.now(UTC).isoformat(timespec="seconds"), "operators": operators}
    (out_dir / "build.json").write_text(json.dumps(record, indent=2))
    (Path(build_dir) / "latest.txt").write_text(build_id)

    loaded, message = (_load_neo4j(facts, significance(graph), build_id) if load_neo4j
                       else (False, "skipped (--no-neo4j)"))
    return BuildResult(build_id, out_dir, counts, loaded, message)
