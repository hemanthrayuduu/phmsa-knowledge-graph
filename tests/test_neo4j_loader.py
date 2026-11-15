from decimal import Decimal

import numpy as np
import pytest
import yaml
from rdflib import URIRef

from phmsa_kg import config
from phmsa_kg.facts.models import DecadeMileage
from phmsa_kg.facts.rdf import KG, to_graph
from phmsa_kg.ids import mileage_iri, operator_iri
from phmsa_kg.load.neo4j_loader import expected_counts, load, reconcile, to_rows

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())


def test_rows(tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    assert {r["from"] for r in rels["REPORTED_BY"]} == {i.iri for i in tiny_facts.incidents}
    assert {row["iri"] for row in nodes["Incident"]} == {i.iri for i in tiny_facts.incidents}


def test_mileage_output_names(tiny_facts):
    """The bucket names are what later Cypher and SPARQL depend on: a drifted name would fail silently."""
    unit = mileage_iri("hl", 11169, 2020, "MI")
    facts = tiny_facts.model_copy(deep=True)
    facts.mileage.append(DecadeMileage(iri=unit, system="hl", operator_iri=operator_iri(11169), year=2020, state="MI",
                                       miles=10.0, onshore_miles=9.0, reports=["1"],
                                       by_decade={"unknown": 1.0, "pre-1940": 3.0, "1950s": 5.0}))
    facts.incidents[0].mileage_unit_iri = unit
    nodes, rels = to_rows(facts, {}, MAPPING)
    (node,) = nodes["Mileage"]
    assert {k: v for k, v in node.items() if k.startswith("onshore_miles")} == {
        "onshore_miles": 9.0, "onshore_miles_unknown_decade": 1.0, "onshore_miles_pre_1940": 3.0,
        "onshore_miles_1950s": 5.0}
    assert rels["IN_UNIT"] == [{"from": facts.incidents[0].iri, "to": unit}]  # the incident without a unit has no link
    g = to_graph(facts)
    s = URIRef(unit)
    assert {(p, o.toPython()) for p, o in g.predicate_objects(s) if str(p).startswith(str(KG.onshoreMiles))} == {
        (KG.onshoreMiles, Decimal("9.0")), (KG.onshoreMilesUnknownDecade, Decimal("1.0")),
        (KG.onshoreMilesPre1940, Decimal("3.0")), (KG.onshoreMiles1950s, Decimal("5.0"))}
    assert set(g.subject_objects(KG.inMileageUnit)) == {(URIRef(facts.incidents[0].iri), s)}


@pytest.mark.neo4j
def test_load_is_idempotent(neo4j_driver, tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    first = load(nodes, rels, neo4j_driver, MAPPING)
    second = load(nodes, rels, neo4j_driver, MAPPING)
    assert first == second and first["Incident"] == len(tiny_facts.incidents)


@pytest.mark.neo4j
def test_wipe_refuses_a_database_that_is_not_ours(neo4j_driver):
    from phmsa_kg.load.neo4j_loader import ForeignDatabase, clear_database

    with neo4j_driver.session() as session:
        session.run("CREATE (:SomeoneElsesData {keep: true})").consume()
    try:
        with pytest.raises(ForeignDatabase):
            clear_database(neo4j_driver, MAPPING)
        with neo4j_driver.session() as session:
            assert session.run("MATCH (n:SomeoneElsesData) RETURN count(n) AS c").single()["c"] == 1
    finally:
        with neo4j_driver.session() as session:
            session.run("MATCH (n:SomeoneElsesData) DELETE n").consume()


@pytest.mark.neo4j
def test_load_failure_after_wipe_is_reported(neo4j_driver, tiny_facts, monkeypatch):
    import neo4j

    from phmsa_kg import build

    def broken_load(*args, **kwargs):
        raise neo4j.exceptions.ClientError("simulated failure mid-load")

    monkeypatch.setattr(build, "load", broken_load)
    loaded, message = build._load_neo4j(tiny_facts, {}, "test-build")
    assert not loaded and message.startswith("failed")


def _operators(plan: dict) -> list[str]:
    return [plan["operatorType"], *(op for child in plan.get("children", []) for op in _operators(child))]


@pytest.mark.neo4j
def test_relationship_load_uses_the_iri_index(neo4j_driver, tiny_facts):
    from phmsa_kg.load.neo4j_loader import relationship_query

    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)  # creates the uniqueness constraints on iri
    start, end = MAPPING["endpoints"]["REPORTED_BY"]
    with neo4j_driver.session() as session:
        plan = session.run("EXPLAIN " + relationship_query("REPORTED_BY", start, end), rows=[]).consume().plan
    operators = _operators(plan)
    assert not any("AllNodesScan" in o for o in operators), operators
    assert any("NodeUniqueIndexSeek" in o for o in operators), operators


def test_material_mileage_output_names(tiny_facts):
    from phmsa_kg.facts.models import MaterialMileage
    from phmsa_kg.ids import material_mileage_iri

    unit = material_mileage_iri("hl", 11169, 2020)
    facts = tiny_facts.model_copy(deep=True)
    facts.material_mileage.append(MaterialMileage(
        iri=unit, system="hl", operator_iri=operator_iri(11169), year=2020, miles=10.0, onshore_miles=9.0,
        by_material={"steel-cp-bare": 4.0, "cast-iron": 1.0, "other": 2.0}))
    nodes, rels = to_rows(facts, {}, MAPPING)
    (node,) = nodes["MaterialMileage"]
    assert {k: v for k, v in node.items() if k.startswith("onshore_miles")} == {
        "onshore_miles": 9.0, "onshore_miles_steel_cp_bare": 4.0, "onshore_miles_cast_iron": 1.0,
        "onshore_miles_other_material": 2.0}
    assert rels["MATERIAL_FOR_OPERATOR"] == [{"from": unit, "to": operator_iri(11169)}]
    g = to_graph(facts)
    assert {(p, o.toPython()) for p, o in g.predicate_objects(URIRef(unit)) if str(p).startswith(str(KG.onshoreMiles))} == {
        (KG.onshoreMiles, Decimal("9.0")), (KG.onshoreMilesSteelCpBare, Decimal("4.0")),
        (KG.onshoreMilesCastIron, Decimal("1.0")), (KG.onshoreMilesOtherMaterial, Decimal("2.0"))}


@pytest.mark.neo4j
def test_clear_keeps_investigations(neo4j_driver):
    from phmsa_kg.load.neo4j_loader import clear_database

    with neo4j_driver.session() as s:  # an Investigation saved earlier survives, so look at this test's own node
        s.run("CREATE (:Investigation {iri: 'test-clear-keeps'}), (:Incident {iri: 'x'})").consume()
    try:
        clear_database(neo4j_driver, MAPPING)
        with neo4j_driver.session() as s:
            assert s.run("MATCH (n:Investigation {iri: 'test-clear-keeps'}) RETURN count(n) AS c").single()["c"] == 1
            assert s.run("MATCH (n:Incident) RETURN count(n) AS c").single()["c"] == 0
    finally:
        with neo4j_driver.session() as s:
            s.run("MATCH (n:Investigation {iri: 'test-clear-keeps'}) DELETE n").consume()


@pytest.mark.neo4j
def test_load_counts_relationships_and_reconciles(neo4j_driver, tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    counts = load(nodes, rels, neo4j_driver, MAPPING)
    assert counts["REPORTED_BY"] == len(tiny_facts.incidents)
    assert reconcile(expected_counts(nodes, rels), counts, "Neo4j") == []


@pytest.mark.neo4j
def test_missing_endpoint_is_a_mismatch(neo4j_driver, tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    rels["REPORTED_BY"].append({"from": tiny_facts.incidents[0].iri, "to": "urn:no-such-operator"})
    counts = load(nodes, rels, neo4j_driver, MAPPING)
    assert reconcile(expected_counts(nodes, rels), counts, "Neo4j") == [
        f"REPORTED_BY: {len(tiny_facts.incidents) + 1} in the build, {len(tiny_facts.incidents)} in Neo4j"]


@pytest.mark.neo4j
def test_cq3_query_runs_read_only(neo4j_driver, monkeypatch, tmp_path):
    import neo4j

    from phmsa_kg.ask import ask_neo4j_cq3

    (tmp_path / "cq3.cypher").write_text("CREATE (:Probe) RETURN 1 AS number")
    monkeypatch.setattr(config, "QUERIES_DIR", tmp_path)
    with pytest.raises(neo4j.exceptions.ClientError):
        ask_neo4j_cq3(neo4j_driver)


@pytest.mark.neo4j
def test_a_chunk_is_its_own_nearest_neighbour(neo4j_driver, every_kind_of_fact):
    from phmsa_kg.embed import StubEmbedder
    from phmsa_kg.facts.chunks import narrative_chunks, rule_chunks
    from phmsa_kg.load.neo4j_loader import create_vector_indexes

    facts = every_kind_of_fact
    chunks = [c for i in facts.incidents for c in narrative_chunks(i.iri, f"The made-up narrative of {i.iri}.")]
    chunks += rule_chunks(facts)
    stub = StubEmbedder(dim=16)
    vectors = np.array(stub.embed([c.text for c in chunks]), dtype=np.float32)
    nodes, rels = to_rows(facts, {}, MAPPING, chunks, vectors)
    counts = load(nodes, rels, neo4j_driver, MAPPING)
    assert create_vector_indexes(neo4j_driver, stub.dim) == ["narrative_chunks", "rule_chunks"]
    assert reconcile(expected_counts(nodes, rels), counts, "Neo4j") == []
    assert counts["NarrativeChunk"] == len(facts.incidents) and counts["HAS_NARRATIVE"] == len(facts.incidents)
    assert counts["RuleChunk"] == 2 and counts["HAS_TEXT"] == 2
    with neo4j_driver.session() as session:
        for index, kind in (("narrative_chunks", "narrative"), ("rule_chunks", "rule")):
            for chunk in (c for c in chunks if c.kind == kind):
                top = session.run("CALL db.index.vector.queryNodes($index, 3, $vector) YIELD node, score "
                                  "RETURN node.iri AS iri, score ORDER BY score DESC",
                                  index=index, vector=stub.embed([chunk.text])[0]).data()
                assert top[0]["iri"] == chunk.iri and top[0]["score"] > 0.99 > top[1]["score"]
        paragraph = session.run("MATCH (:Section {number: '195.452'})-[:HAS_TEXT]->(c:RuleChunk) "
                                "RETURN c.paragraph_iri AS p ORDER BY p").data()
        assert [r["p"] for r in paragraph] == [f"{facts.sections[1].iri}/h", f"{facts.sections[1].iri}/h/2"]
    assert create_vector_indexes(neo4j_driver, None) == []  # a build without vectors leaves no index behind
    with neo4j_driver.session() as session:
        assert session.run("SHOW INDEXES YIELD name WHERE name IN ['narrative_chunks', 'rule_chunks'] "
                           "RETURN count(*) AS c").single()["c"] == 0
