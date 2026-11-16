"""Build the slice or every operator: check the snapshot, build facts, apply the significance rules, check they agree
with PHMSA's flag, pass the gate, write, load."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import neo4j
import numpy as np
import yaml

from phmsa_kg import config
from phmsa_kg.cfr.parse import parse_part, stub_sections
from phmsa_kg.cfr.terms import terms_in_part
from phmsa_kg.cfr.versions import read_versions
from phmsa_kg.embed import Embedder, embed_all, local_embedder
from phmsa_kg.extract.labels import final_orders_for, outcomes_from_labels, read_manifest
from phmsa_kg.facts.chunks import Chunk, narrative_chunks, rule_chunks
from phmsa_kg.facts.findings import build_findings
from phmsa_kg.facts.models import Cause, FactSet, Incident, Manufacturer, Section
from phmsa_kg.facts.rdf import to_graph, write_graphs
from phmsa_kg.ids import manufacturer_iri
from phmsa_kg.ingest.enforcement import link_citations, read_cases
from phmsa_kg.ingest.incidents import read_incidents
from phmsa_kg.ingest.manufacturers import read_lookup
from phmsa_kg.ingest.mileage import mileage_unit, read_decade_mileage, read_material_mileage
from phmsa_kg.ingest.narratives import read_narratives
from phmsa_kg.ingest.operators import Observation, collect_operators
from phmsa_kg.load.graphdb import GraphDBError, graphdb_unavailable, load_graphdb, mcp_answers, setup_graphdb
from phmsa_kg.load.neo4j_loader import (
    ForeignDatabase,
    clear_database,
    create_vector_indexes,
    expected_counts,
    load,
    mark_build,
    reconcile,
    relink_investigations,
    to_rows,
)
from phmsa_kg.report import build_report
from phmsa_kg.snapshot.verify import code_commit, verify_snapshot
from phmsa_kg.validate.gate import GateFailed, apply_rules, run_gate, significance
from phmsa_kg.validate.links import Rate, check_links, link_rates, read_baselines


@dataclass
class BuildResult:
    build_id: str
    out_dir: Path
    counts: dict[str, int | str]
    neo4j_loaded: bool
    neo4j_message: str = ""
    links: dict[str, Rate] | None = None
    graphdb_message: str = ""
    embeddings_message: str = ""


class LinksBelowBaseline(Exception):
    """A join rate fell more than half a point below its accepted baseline."""

    def __init__(self, problems: list[str]):
        super().__init__("A link rate fell below its baseline: " + "; ".join(problems))
        self.problems = problems


class SignificanceMismatch(Exception):
    """The significance rule and PHMSA's own flag disagree about some incidents, so the build isn't written."""

    def __init__(self, iris: list[str]):
        super().__init__(f"The significance rule disagrees with PHMSA's flag on {len(iris)} incidents.")
        self.iris = iris


def _input(raw_dir: Path, default: Path) -> Path:
    return Path(raw_dir) / default.relative_to(config.RAW_DIR)


def _operator_id(iri: str) -> int:
    return int(iri.rsplit("/", 1)[1])


def link_manufacturers(incidents: list[Incident], lookup: dict[str, str],
                       quarantine: list[str] | None = None) -> list[Manufacturer]:
    """Set each incident's manufacturer from the lookup, and return the manufacturers found, by name. A spelling the
    table says is no manufacturer gives none; a spelling missing from the table gives none too, and is listed once in
    `quarantine`."""
    spellings: dict[str, set[str]] = {}
    missing: set[str] = set()
    for incident in incidents:
        spelling = incident.manufacturer_as_written
        if spelling is None:
            continue
        if spelling not in lookup:
            missing.add(spelling)
        elif lookup[spelling]:
            incident.manufacturer_iri = manufacturer_iri(lookup[spelling])
            spellings.setdefault(lookup[spelling], set()).add(spelling)
    if quarantine is not None:
        quarantine += [f"manufacturer spelling not in the lookup: {spelling!r}" for spelling in sorted(missing)]
    named: dict[str, str] = {}  # IRI -> the name that minted it
    for name in sorted(lookup.values()):
        if name and named.setdefault(manufacturer_iri(name), name) != name:
            raise ValueError(f"The manufacturer names {named[manufacturer_iri(name)]!r} and {name!r} both give the IRI "
                             f"{manufacturer_iri(name)}: rename one in the lookup table")
    return [Manufacturer(iri=manufacturer_iri(name), name=name, spellings=sorted(found))
            for name, found in sorted(spellings.items())]


def check_paragraph_iris(sections: Iterable[Section]) -> None:
    """Raise ValueError naming the first paragraph IRI that two paragraphs of the rules share."""
    seen: set[str] = set()
    for section in sections:
        for paragraph in section.paragraphs:
            if paragraph.iri in seen:
                raise ValueError(f"Two paragraphs share the IRI {paragraph.iri}: the paragraph parser guessed a level "
                                 "twice, so the rules can't be built unambiguously")
            seen.add(paragraph.iri)


def build_facts(raw_dir: Path, operators: Iterable[int] | None, quarantine: list[str] | None = None,
                labels: Path = config.ORDER_LABELS_FILE) -> FactSet:
    """Read every source for the operators, or for every operator when `operators` is None. Rows a reader can't use
    are listed in `quarantine`. Order outcomes come from the maintainer's hand labels in `labels` only (Decision 4):
    until it holds labels, no outcome reaches the graph."""
    operators = None if operators is None else list(operators)
    incidents: list[Incident] = []
    cause_by_iri: dict[str, Cause] = {}
    names: list[Observation] = []  # every name a filing gives an operator, to name the operators from the latest
    for file in ("hl", "gt"):
        found, _, found_causes = read_incidents(_input(raw_dir, config.INCIDENT_FILES[file][0]), file, operators,
                                                quarantine, names)
        incidents += found
        for cause in found_causes:
            cause_by_iri.setdefault(cause.iri, cause)
    causes = list(cause_by_iri.values())
    manufacturers = link_manufacturers(incidents, read_lookup(config.MANUFACTURER_LOOKUP), quarantine)
    cases, categories = read_cases(_input(raw_dir, config.ENFORCEMENT_FILE), operators, {i.iri for i in incidents},
                                   quarantine)
    mileage = read_decade_mileage(operators, quarantine=quarantine, dirs=(_input(raw_dir, config.ANNUAL_HL_DIR),
                                                                          _input(raw_dir, config.ANNUAL_GT_DIR)),
                                  names=names)
    material_mileage = read_material_mileage(operators, quarantine=quarantine,
                                             dirs=(_input(raw_dir, config.ANNUAL_HL_DIR),
                                                   _input(raw_dir, config.ANNUAL_GT_DIR)), names=names)
    units = {m.iri for m in mileage}
    for incident in incidents:
        incident.mileage_unit_iri = mileage_unit(incident, units)
    names += [(_operator_id(c.operator_iri), c.opened, c.operator_name) for c in cases]
    # An operator can have cases or mileage but no incidents: every one referenced gets a node.
    referenced = ({_operator_id(i.operator_iri) for i in incidents} | {_operator_id(c.operator_iri) for c in cases}
                  | {_operator_id(m.operator_iri) for m in mileage}
                  | {_operator_id(m.operator_iri) for m in material_mileage})
    ops = collect_operators(names, referenced)
    ecfr = _input(raw_dir, config.ECFR_DIR)
    part_files = (_input(raw_dir, config.ECFR_191_FILE), ecfr / "part-192.xml", ecfr / "part-195.xml")
    parsed_parts = [parse_part(path) for path in part_files]
    sections = [section for part in parsed_parts for section in part]
    check_paragraph_iris(sections)
    terms = [term for path, part in zip(part_files, parsed_parts) for term in terms_in_part(path, part)]
    versions = [v for part in ("191", "192", "195") for v in read_versions(part, raw_dir)]
    link_citations(cases, sections, versions)
    parsed = {s.number for s in sections}
    wanted = {v.section_number for c in cases for v in c.violations if v.section_number}
    wanted |= {number for s in sections for number in s.refers_to}
    stubs = stub_sections(sorted(wanted - parsed), _input(raw_dir, config.TOC_FILE))
    orders_dir = _input(raw_dir, config.FINAL_ORDERS_DIR)
    final_orders = final_orders_for(orders_dir / "manifest.csv", cases)
    problems: list[str] = []
    # the whole sample, so a slice build only counts labels for cases outside it rather than quarantining them
    outcomes = outcomes_from_labels(labels, cases, final_orders, problems,
                                    sample=[row["cpf"] for row in read_manifest(orders_dir)])
    if quarantine is not None:
        quarantine += problems
    return FactSet(operators=ops, manufacturers=manufacturers, causes=causes, categories=categories, incidents=incidents, cases=cases,
                   sections=sections + stubs, terms=terms, versions=versions,
                   mileage=mileage, material_mileage=material_mileage, final_orders=final_orders,
                   order_outcomes=outcomes)


def _rules_notes(facts: FactSet) -> str:
    """What the build report says about the rules: the versions whose dated file lacks the section, and how many terms
    this method finds beside the profile's count."""
    lines = [f"{v.iri}: its dated file doesn't hold the section" for v in facts.versions
             if v.text is None and not v.removed]
    in_192_195 = sum(not t.section_number.startswith("191.") for t in facts.terms)
    lines.append(f"defined terms in Parts 192 and 195: {in_192_195} here, beside the profile's 141: this method counts "
                 "every paragraph that opens with an italic term and a defining verb, once per section")
    return "".join(line + "\n" for line in lines)


def significance_agreement(facts: FactSet, reasons: dict[str, list[str]]) -> tuple[int, list[str]]:
    """How many incidents were checked, and the IRIs where the rule (any reason) and PHMSA's flag disagree."""
    disagree = [i.iri for i in facts.incidents if bool(reasons.get(i.iri)) != i.phmsa_significant_flag]
    return len(facts.incidents), sorted(disagree)


def build_chunks(facts: FactSet, raw_dir: Path, operators: Iterable[int] | None,
                 narratives: dict[str, str] | None = None) -> tuple[list[Chunk], int]:
    """The narrative chunks of the incidents in `facts`, then the rule chunks, and how many narratives were read
    (`narratives`, when the caller has read them already). Raises `UnscrubbedSnapshot` when the snapshot's narratives
    aren't scrubbed."""
    if narratives is None:
        narratives = read_narratives(raw_dir, operators)
    known = {i.iri for i in facts.incidents}
    chunks = [c for iri in sorted(narratives) if iri in known for c in narrative_chunks(iri, narratives[iri])]
    return chunks + rule_chunks(facts), len({c.parent_iri for c in chunks})


def _embed(chunks: list[Chunk], embedder: Embedder | Literal["local", "none"]) -> tuple[Embedder | None, np.ndarray | None, str]:
    """The embedder used, the chunks' vectors, and a line saying what happened. Never reaches the network."""
    if embedder == "none":
        return None, None, "Embeddings skipped: not requested"
    if embedder == "local":
        found, message = local_embedder()
        if found is None:
            return None, None, message
        embedder = found
    vectors = embed_all(embedder, [c.text for c in chunks])
    return embedder, vectors, f"Embedded {len(chunks):,} chunks with {embedder.model_id} ({embedder.revision[:12]})"


def _load_neo4j(facts: FactSet, reasons: dict[str, list[str]], build_id: str, chunks: list[Chunk] = (),  # type: ignore[assignment]
                vectors: np.ndarray | None = None) -> tuple[bool, str]:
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
        except errors as exc:
            return False, f"failed: Neo4j couldn't be cleared ({exc}); run the build again"
        try:
            nodes, rels = to_rows(facts, reasons, mapping, chunks, vectors)
            counts = load(nodes, rels, driver, mapping)
            create_vector_indexes(driver, None if vectors is None else vectors.shape[1])
            mismatches = reconcile(expected_counts(nodes, rels), counts, "Neo4j")
            if mismatches:
                return False, "failed: Neo4j doesn't hold what was built (" + "; ".join(mismatches) + ")"
            mark_build(driver, build_id)
            relink_investigations(driver)  # the clear deleted every node their links reached
        except errors as exc:
            return False, f"failed: Neo4j was cleared but the load didn't finish ({exc}); run the build again"
    return True, f"loaded {sum(len(rows) for rows in nodes.values())} nodes"


def _load_graphdb(out_dir: Path) -> str:
    """Load the build's rules graph into GraphDB when it can be used, and say what happened. Never raises: GraphDB is
    optional, and rdflib answers every SPARQL question without it."""
    reason = graphdb_unavailable()
    if reason:
        return f"GraphDB skipped: {reason}"
    try:
        setup_graphdb()  # safe to repeat: a fresh GraphDB gets its security, repository and reader on the first build
        loaded = load_graphdb(out_dir)
        wanted = {info["iri"]: info["triples"] for info in json.loads((out_dir / "graphs.json").read_text()).values()
                  if info["graphdb"]}
    except (OSError, GraphDBError) as exc:
        return f"GraphDB failed: {exc}"
    mismatches = reconcile(wanted, loaded, "GraphDB")
    if mismatches:
        return "GraphDB failed: it doesn't hold what was built (" + "; ".join(mismatches) + ")"
    return f"GraphDB loaded {sum(loaded.values())} statements (GET /mcp {'answers' if mcp_answers() else 'does not answer'})"


def build_slice(data_dir: Path = config.DATA_DIR, build_dir: Path = config.BUILD_DIR,
                operators: Iterable[int] | None = config.SLICE_OPERATORS, load_neo4j: bool = True,
                embedder: Embedder | Literal["local", "none"] = "none") -> BuildResult:
    """Build the slice, or every operator when `operators` is None (the build ID then starts `all-`, not `slice-`).

    The chunks (narratives and rule text) are always written. `embedder` "local" embeds them with the model in the
    cache folder when it is there, and skips the vectors when it isn't; "none" skips them; an object is used as is."""
    started = datetime.now(UTC)
    snapshot = verify_snapshot(data_dir, config.BUILD_SOURCES)  # raises SnapshotMismatch: nothing is read unchecked
    commit = code_commit()
    # build_facts and build.json both need them: an iterator would be used up by the first
    operators = None if operators is None else list(operators)
    quarantine: list[str] = []
    facts = build_facts(Path(data_dir) / "raw", operators, quarantine)
    texts = read_narratives(Path(data_dir) / "raw", operators)  # UnscrubbedSnapshot stops here
    chunks, narratives_read = build_chunks(facts, Path(data_dir) / "raw", operators, texts)
    # what a model read in the narratives reaches the build only from the result cache, and only once the read-all
    # decision is made (D40): without it these are empty, and the graph and Neo4j hold no finding and no reading
    facts.findings, facts.readings = build_findings(facts, texts)
    graph = apply_rules(to_graph(facts), config.RULES_FILE)
    reasons = significance(graph)
    checked, disagree = significance_agreement(facts, reasons)
    failures: list[Exception] = []  # every gate runs, so the report lists each failure; the first is raised
    try:
        report = run_gate(graph, config.SHAPES_FILE)
    except GateFailed as gate:
        failures.append(gate)
        report = gate.report
    if disagree:
        failures.append(SignificanceMismatch(disagree))
    rates = link_rates(facts)
    baselines = read_baselines(config.LINK_BASELINES)
    gated = operators is None  # the baselines are measured on the full build: a slice's rates are only reported
    problems = check_links(rates, baselines) if gated else []
    if problems:
        failures.append(LinksBelowBaseline(problems))

    build_id = ("slice-" if operators is not None else "all-") + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(build_dir) / build_id
    while out_dir.exists():  # two builds in one second: never write over the earlier one
        build_id += "x"
        out_dir = Path(build_dir) / build_id
    out_dir.mkdir(parents=True)
    counts: dict[str, int | str] = {
        "operators": len(facts.operators),
        "manufacturers": len(facts.manufacturers),
        "incidents": len(facts.incidents),
        "cases": len(facts.cases),
        "alleged_violations": sum(len(c.violations) for c in facts.cases),
        "final_orders": len(facts.final_orders),
        "order_outcomes": len(facts.order_outcomes),
        "narrative_findings": len(facts.findings),
        "narrative_readings": len(facts.readings),
        "sections": sum(not s.stub for s in facts.sections),
        "stubs": sum(s.stub for s in facts.sections),
        "paragraphs": sum(len(s.paragraphs) for s in facts.sections),
        "terms": len(facts.terms),
        "terms_in_parts_192_195": sum(not t.section_number.startswith("191.") for t in facts.terms),
        "section_versions": len(facts.versions),
        "section_versions_without_text": sum(v.text is None and not v.removed for v in facts.versions),
        "mileage": len(facts.mileage),
        "material_mileage": len(facts.material_mileage),
        "narratives": narratives_read,
        "narrative_chunks": sum(c.kind == "narrative" for c in chunks),
        "rule_chunks": sum(c.kind == "rule" for c in chunks),
        "triples": len(graph),
        "quarantined": len(quarantine),
        "significance_agreement": f"{checked - len(disagree)}/{checked}",
    }
    reasons_text = [problem for failure in failures
                    for problem in (failure.problems if isinstance(failure, LinksBelowBaseline) else [str(failure)])]
    (out_dir / "gate-report.txt").write_text(report)
    (out_dir / "quarantine.txt").write_text("".join(line + "\n" for line in quarantine))
    (out_dir / "links.json").write_text(json.dumps({n: r.model_dump(mode="json") for n, r in rates.items()}, indent=2))
    (out_dir / "build-report.md").write_text(build_report(
        build_id=build_id, snapshot_tag=snapshot.tag, commit=commit, counts=counts, facts=facts, rates=rates,
        baselines=baselines, failures=reasons_text, quarantine=quarantine,
        significance_note=str(counts["significance_agreement"]), started=started, finished=datetime.now(UTC),
        rules_notes=_rules_notes(facts), gated=gated))
    if failures:  # the reports are written so the failure can be diagnosed; latest.txt keeps the last good build
        raise failures[0]
    write_graphs(graph, snapshot, build_id, out_dir, commit=commit, started=started)  # graphs/*.nt, graphs.json
    (out_dir / "facts.json").write_text(facts.model_dump_json())
    with (out_dir / "chunks.jsonl").open("w") as handle:  # narrative text: stays in data/build, which git ignores
        for c in chunks:
            handle.write(json.dumps({"iri": c.iri, "kind": c.kind, "parent": c.parent_iri, "n": c.n, "text": c.text}) + "\n")
    used, vectors, embeddings_message = _embed(chunks, embedder)
    embedding = None
    if used is not None and vectors is not None:
        embedding = {"model": used.model_id, "revision": used.revision, "dim": used.dim}
        np.save(out_dir / "embeddings.npy", vectors)
        (out_dir / "embeddings.json").write_text(json.dumps(embedding | {"rows": [c.iri for c in chunks]}))
    (out_dir / "significance.json").write_text(json.dumps(reasons))  # incident IRI -> the rule's reasons
    (out_dir / "counts.json").write_text(json.dumps(counts, indent=2))
    (out_dir / "rules-notes.txt").write_text(_rules_notes(facts))
    record = {"build_id": build_id, "snapshot": snapshot.tag, "code_commit": commit,
              "started": started.isoformat(timespec="seconds"),
              "finished": datetime.now(UTC).isoformat(timespec="seconds"), "operators": operators,
              "embedding": embedding}
    (out_dir / "build.json").write_text(json.dumps(record, indent=2))
    (Path(build_dir) / "latest.txt").write_text(build_id)

    loaded, message = (_load_neo4j(facts, reasons, build_id, chunks, vectors) if load_neo4j
                       else (False, "skipped (--no-neo4j)"))
    graphdb_message = _load_graphdb(out_dir) if load_neo4j else ""  # --no-neo4j builds the RDF graph only
    return BuildResult(build_id, out_dir, counts, loaded, message, links=rates, graphdb_message=graphdb_message,
                       embeddings_message=embeddings_message)
