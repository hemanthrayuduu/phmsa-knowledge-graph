import pytest
import yaml

from phmsa_kg import config
from phmsa_kg.load.neo4j_loader import load, to_rows

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())


def test_rows(tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    assert {r["from"] for r in rels["REPORTED_BY"]} == {i.iri for i in tiny_facts.incidents}
    assert {row["iri"] for row in nodes["Incident"]} == {i.iri for i in tiny_facts.incidents}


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
