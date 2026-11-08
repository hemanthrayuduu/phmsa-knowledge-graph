from decimal import Decimal

import pytest
import yaml
from rdflib import URIRef

from phmsa_kg import config
from phmsa_kg.facts.models import DecadeMileage
from phmsa_kg.facts.rdf import KG, to_graph
from phmsa_kg.ids import mileage_iri, operator_iri
from phmsa_kg.load.neo4j_loader import load, to_rows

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
