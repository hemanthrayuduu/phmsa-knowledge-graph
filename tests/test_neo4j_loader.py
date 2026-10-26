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
    first = load(nodes, rels, neo4j_driver)
    second = load(nodes, rels, neo4j_driver)
    assert first == second and first["Incident"] == len(tiny_facts.incidents)
