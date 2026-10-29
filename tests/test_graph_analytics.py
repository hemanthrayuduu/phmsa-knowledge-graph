from datetime import date

import pytest
import yaml
from conftest import ANALYTICS_EXCAVATION, analytics_facts, analytics_incident

from phmsa_kg import config
from phmsa_kg.analytics.graph import central_rules, operator_communities
from phmsa_kg.facts.models import AllegedViolation, Case
from phmsa_kg.ids import case_iri, operator_iri, violation_iri
from phmsa_kg.load.neo4j_loader import load, save_communities, to_rows

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())
AS_OF = date(2022, 12, 31)  # after every incident in the builder's data


def load_facts_into(driver, facts) -> None:
    nodes, rels = to_rows(facts, {}, MAPPING)
    load(nodes, rels, driver, MAPPING)


@pytest.mark.neo4j
def test_operator_communities_find_the_two_groups(neo4j_driver):
    load_facts_into(neo4j_driver, analytics_facts())
    communities = operator_communities(neo4j_driver, "hl", AS_OF)
    assert [(c["community"], c["size"], c["members"]) for c in communities] == [(1, 3, [101, 102, 103]),
                                                                                (2, 3, [201, 202, 203])]
    assert communities[0]["top_causes"] == [{"cause": "CORROSION FAILURE", "share": 1.0}]
    assert communities[1]["top_causes"] == [{"cause": "EXCAVATION DAMAGE", "share": 1.0}]


@pytest.mark.neo4j
def test_small_operators_are_left_out(neo4j_driver):
    load_facts_into(neo4j_driver, analytics_facts())
    communities = operator_communities(neo4j_driver, "hl", AS_OF)
    assert 301 not in {member for c in communities for member in c["members"]}
    assert communities.profiled == 6 and communities.unclustered == 0  # 301 was never profiled, so it isn't counted


@pytest.mark.neo4j
def test_communities_ignore_the_future(neo4j_driver):
    facts = analytics_facts()
    load_facts_into(neo4j_driver, facts)
    before = operator_communities(neo4j_driver, "hl", AS_OF)
    facts.incidents += [analytics_incident(f"F{n}", 101, ANALYTICS_EXCAVATION, date(2023, 6, 1 + n)) for n in range(6)]
    load_facts_into(neo4j_driver, facts)
    assert operator_communities(neo4j_driver, "hl", AS_OF) == before


@pytest.mark.neo4j
def test_communities_repeat_exactly(neo4j_driver):
    load_facts_into(neo4j_driver, analytics_facts())
    first = operator_communities(neo4j_driver, "hl", AS_OF)
    second = operator_communities(neo4j_driver, "hl", AS_OF)
    assert first == second and first
    with neo4j_driver.session() as session:
        left = session.run("CALL gds.graph.list() YIELD graphName WHERE graphName STARTS WITH 'phmsa-' "
                           "RETURN count(*) AS c").single()["c"]
    assert left == 0


@pytest.mark.neo4j
def test_central_rules_leave_out_incorporation_sections(neo4j_driver):
    facts = analytics_facts()
    facts.cases.append(Case(
        iri=case_iri("1-2020"), cpf="1-2020", operator_iri=operator_iri(101), case_type="Notice of Probable Violation",
        opened=date(2020, 1, 2),
        violations=[AllegedViolation(iri=violation_iri("1-2020", f"195.10({letter})"), case_iri=case_iri("1-2020"),
                                     citation=f"195.10({letter})", section_number="195.10", paragraph=letter,
                                     category_iri=None) for letter in "ab"]))
    load_facts_into(neo4j_driver, facts)
    result = central_rules(neo4j_driver)
    numbers = [rule["number"] for rule in result["rules"]]
    assert "195.3" not in numbers and numbers[0] == "195.10"
    assert (result["rules"][0]["title"], result["rules"][0]["citations"]) == ("Section 195.10", 2)
    assert result["left_out"] == [{"number": "195.3", "referenced_by": 4}]


@pytest.mark.neo4j
def test_save_communities_replaces(neo4j_driver):
    load_facts_into(neo4j_driver, analytics_facts())
    communities = operator_communities(neo4j_driver, "hl", AS_OF)
    assert save_communities(neo4j_driver, communities, "hl", AS_OF) == 6
    assert save_communities(neo4j_driver, communities, "hl", AS_OF) == 6
    with neo4j_driver.session() as session:
        assert session.run("MATCH (c:Community) RETURN count(c) AS c").single()["c"] == 2
        assert session.run("MATCH (:Operator)-[r:IN_COMMUNITY]->(:Community) RETURN count(r) AS c").single()["c"] == 6
        first = session.run("MATCH (c:Community {iri: $iri}) RETURN c", iri=f"{config.ID}community/hl/{AS_OF}/1"
                            ).single()["c"]
    assert (first["system"], first["size"], first["top_causes"], first["top_shares"]) == (
        "hl", 3, ["CORROSION FAILURE"], [1.0])
    assert first["as_of"].to_native() == AS_OF
