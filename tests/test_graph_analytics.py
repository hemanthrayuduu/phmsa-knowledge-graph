from datetime import date

import pytest
import yaml
from conftest import ANALYTICS_EXCAVATION, analytics_case, analytics_facts, analytics_incident

from phmsa_kg import config
from phmsa_kg.analytics.graph import (
    Embedding,
    central_rules,
    nearest,
    operator_communities,
    penalty_lookalikes,
    similar_operators,
    similarities,
)
from phmsa_kg.facts.models import AllegedViolation, Case, Category, Operator
from phmsa_kg.ids import case_iri, category_iri, operator_iri, violation_iri
from phmsa_kg.load.neo4j_loader import load, save_communities, save_similarities, to_rows

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())
AS_OF = date(2022, 12, 31)  # after every incident in the builder's data
LOOKALIKE_AS_OF = date(2021, 12, 31)  # after every incident and earlier case in the builder's data, before the later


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

    # A different set for the same system and date replaces the first: one community fewer, 201 moved into the first.
    other_date = date(2021, 12, 31)
    assert save_communities(neo4j_driver, communities, "gt", AS_OF) == 6
    assert save_communities(neo4j_driver, communities, "hl", other_date) == 6
    merged = [{"community": 1, "size": 4, "members": [101, 102, 103, 201],
               "top_causes": [{"cause": "CORROSION FAILURE", "share": 0.75}]}]
    assert save_communities(neo4j_driver, merged, "hl", AS_OF) == 4
    with neo4j_driver.session() as session:
        def communities_of(system: str, as_of: date) -> list[str]:
            return [row["iri"] for row in session.run(
                "MATCH (c:Community {system: $system, as_of: $as_of}) RETURN c.iri AS iri ORDER BY iri",
                system=system, as_of=as_of)]

        def links_of(system: str, as_of: date) -> int:
            return session.run("MATCH (:Operator)-[r:IN_COMMUNITY]->(:Community {system: $system, as_of: $as_of}) "
                               "RETURN count(r) AS c", system=system, as_of=as_of).single()["c"]

        moved = [row["iri"] for row in session.run(
            "MATCH (:Operator {operator_id: 201})-[:IN_COMMUNITY]->(c:Community {system: 'hl', as_of: $as_of}) "
            "RETURN c.iri AS iri", as_of=AS_OF)]
        assert communities_of("hl", AS_OF) == [f"{config.ID}community/hl/{AS_OF}/1"]  # the second one is gone
        assert links_of("hl", AS_OF) == 4 and moved == [f"{config.ID}community/hl/{AS_OF}/1"]
        for system, as_of in (("gt", AS_OF), ("hl", other_date)):  # the other system and the other date are untouched
            assert len(communities_of(system, as_of)) == 2 and links_of(system, as_of) == 6


def test_nearest_ranks_by_exact_cosine_then_operator_id():
    vectors = {1: [1.0, 0.0], 2: [1.0, 1.0], 3: [2.0, 2.0], 4: [0.0, 1.0], 5: [-1.0, 0.0], 6: [0.0, 0.0]}
    embedding = Embedding({operator: f"OPERATOR {operator}" for operator in vectors}, vectors)

    def ranked(k: int, **options) -> dict[int, list[tuple[int, float]]]:
        return {source: [(row["operator_id"], row["similarity"]) for row in found]
                for source, found in nearest(embedding, k, **options).items()}

    # From 1: 2 and 3 point the same way, 45 degrees off (cosine 1/sqrt(2)), so they tie, and the lower ID comes first;
    # 4 is at right angles (0), as is the zero vector 6, which is like nothing (0), the lower ID first; 5 is opposite.
    top = ranked(10)[1]
    assert [operator for operator, _ in top] == [2, 3, 4, 6, 5]
    assert [similarity for _, similarity in top] == pytest.approx([2 ** -0.5, 2 ** -0.5, 0.0, 0.0, -1.0])
    assert top[0][1] == top[1][1]  # an exact tie, not a near one
    assert [operator for operator, _ in ranked(3)[1]] == [2, 3, 4]  # the top k, and no operator is its own neighbour
    assert [operator for operator, _ in ranked(3)[6]] == [1, 2, 3]  # all tied at 0: by ID
    assert [operator for operator, _ in ranked(2, sources=[1], exclude=[2, 4])[1]] == [3, 6]  # excluded ones skipped
    assert list(ranked(2, sources=[1, 99])) == [1]  # an operator that isn't embedded is skipped
    assert list(ranked(2)) == [1, 2, 3, 4, 5, 6]


@pytest.mark.neo4j
def test_identical_profiles_are_each_others_top_lookalike(neo4j_driver):
    load_facts_into(neo4j_driver, analytics_facts(enforcement=True))
    for group in ([101, 102, 103], [201, 202, 203]):
        for operator in group:
            found = similar_operators(neo4j_driver, operator, k=2, as_of=LOOKALIKE_AS_OF)
            assert {row["operator_id"] for row in found} == set(group) - {operator}
            assert [row["similarity"] for row in found] == pytest.approx([1.0, 1.0])
            assert found == sorted(found, key=lambda row: (-row["similarity"], row["operator_id"]))
            assert all(row["name"] == f"OPERATOR {row['operator_id']}" for row in found)
    assert similar_operators(neo4j_driver, 999, as_of=LOOKALIKE_AS_OF) == []  # an operator that isn't there


@pytest.mark.neo4j
def test_lookalikes_ignore_the_future(neo4j_driver):
    facts = analytics_facts(enforcement=True)
    load_facts_into(neo4j_driver, facts)

    def profiles() -> tuple:
        result = penalty_lookalikes(neo4j_driver, LOOKALIKE_AS_OF, k=2)
        return result["threshold"], result["embedded"], {
            operator: similar_operators(neo4j_driver, operator, k=3, as_of=LOOKALIKE_AS_OF)
            for operator in (101, 103, 201, 301, 302, 401)}

    before = profiles()
    assert before[2][401] == []
    facts.operators.append(Operator(iri=operator_iri(401), operator_id=401, name="OPERATOR 401"))
    facts.categories.append(Category(iri=category_iri("Welding"), label="Welding"))
    facts.cases += [analytics_case(f"{operator}-future-{n}", operator, date(2023, n, 1), "Welding", penalty)
                    for operator, penalty in ((103, 5_000_000.0), (401, 100.0)) for n in (1, 2, 3)]
    facts.incidents += [analytics_incident(f"F{n}", 101, ANALYTICS_EXCAVATION, date(2023, 6, 1 + n)) for n in range(6)]
    load_facts_into(neo4j_driver, facts)
    # 401 has three cases, but all later; 103's later cases are far above the threshold. The scores match to the last
    # digit only because the first load's nodes keep their IDs: FastRP's random vectors depend on them.
    assert profiles() == before


@pytest.mark.neo4j
def test_the_large_penalty_threshold_counts_only_penalties_decided_by_as_of(neo4j_driver):
    facts = analytics_facts(enforcement=True)
    # opened before the cutoff, but the penalty was assessed by a final order after it: not known on 2021-12-31
    facts.cases += [analytics_case(f"103-undecided-{n}", 103, date(2021, n, 1), "Corrosion Control", 900_000.0,
                                   final_order=date(2022, 6, n)) for n in (6, 7, 8)]
    load_facts_into(neo4j_driver, facts)

    result = penalty_lookalikes(neo4j_driver, LOOKALIKE_AS_OF, k=2)

    assert result["threshold"] == 18000


@pytest.mark.neo4j
def test_penalty_lookalikes_exclude_targets(neo4j_driver):
    load_facts_into(neo4j_driver, analytics_facts(enforcement=True))
    result = penalty_lookalikes(neo4j_driver, LOOKALIKE_AS_OF, k=2)
    # 19 penalties above 0 were assessed up to then (1,000 to 19,000; a 0 and three blanks don't count): the 90th
    # percentile is the 18th, 18,000. Of the cases opened later, 101 (50,000), 102 (exactly 18,000) and 201 (250,000)
    # meet it; 202 (17,999) does not. Eight operators are profiled: 101 to 103, 201 to 203, and 301 and 302 (three
    # cases each, and 301 has three incidents).
    assert (result["as_of"], result["threshold"], result["embedded"]) == (LOOKALIKE_AS_OF, 18000, 8)
    targets = {target["operator_id"]: target for target in result["targets"]}
    assert list(targets) == [101, 102, 201] and targets[101]["name"] == "OPERATOR 101"
    ids = {operator: [row["operator_id"] for row in target["lookalikes"]] for operator, target in targets.items()}
    # 101 and 102 are each other's twin, but both are targets: they go on to 103 and the near 301
    assert ids[101] == [103, 301] and ids[102] == [103, 301] and set(ids[201]) == {202, 203}
    # Four distinct look-alikes (103, 301, 202, 203): only 202 was assessed a penalty later (17,999). Of the five
    # operators that aren't targets (those and 302), 202 and 302 (5,000) were; 301's later case assessed nothing.
    assert result["hit_rate"] == 1 / 4 and result["base_rate"] == 2 / 5
    assert (result["hits"], result["listed"], result["base_hits"], result["others"]) == (1, 4, 2, 5)
    other_seed = penalty_lookalikes(neo4j_driver, LOOKALIKE_AS_OF, k=2, seed=7)  # the targets don't depend on the seed
    assert [target["operator_id"] for target in other_seed["targets"]] == [101, 102, 201]
    assert (other_seed["threshold"], other_seed["base_rate"]) == (result["threshold"], result["base_rate"])


@pytest.mark.neo4j
def test_save_similarities_replaces(neo4j_driver):
    load_facts_into(neo4j_driver, analytics_facts(enforcement=True))
    for as_of in (LOOKALIKE_AS_OF, AS_OF):  # eight operators, two look-alikes each, as of two dates
        assert save_similarities(neo4j_driver, similarities(neo4j_driver, as_of, k=2), as_of) == 16
    with neo4j_driver.session() as session:  # 302 loses its cases, so it has no profile at either date
        session.run("MATCH (c:EnforcementCase)-[:AGAINST]->(:Operator {operator_id: 302}) DETACH DELETE c").consume()
    assert save_similarities(
        neo4j_driver, similarities(neo4j_driver, LOOKALIKE_AS_OF, k=2), LOOKALIKE_AS_OF) == 14

    def saved(as_of: date) -> list[dict]:
        with neo4j_driver.session() as session:
            return session.run("MATCH (a:Operator)-[r:SIMILAR_TO {as_of: $as_of}]->(b:Operator) RETURN "
                               "a.operator_id AS operator_id, b.operator_id AS neighbour, r.rank AS rank, "
                               "r.score AS score ORDER BY operator_id, rank", as_of=as_of).data()

    replaced = saved(LOOKALIKE_AS_OF)
    assert len(replaced) == 14 and 302 not in {link[end] for link in replaced for end in ("operator_id", "neighbour")}
    for operator in {link["operator_id"] for link in replaced}:  # what is saved is what the function finds
        assert [(link["neighbour"], link["score"]) for link in replaced if link["operator_id"] == operator] == [
            (row["operator_id"], row["similarity"])
            for row in similar_operators(neo4j_driver, operator, k=2, as_of=LOOKALIKE_AS_OF)]
    assert {link["rank"] for link in replaced} == {1, 2}
    untouched = saved(AS_OF)  # the other date still has its 16 links, 302's among them
    assert len(untouched) == 16 and 302 in {link["operator_id"] for link in untouched}

    # Different neighbours altogether: the one link replaces all of that date's, and the other date is still whole
    assert save_similarities(neo4j_driver, {101: [{"operator_id": 201, "similarity": 0.5}]}, LOOKALIKE_AS_OF) == 1
    assert saved(LOOKALIKE_AS_OF) == [{"operator_id": 101, "neighbour": 201, "rank": 1, "score": 0.5}]
    assert saved(AS_OF) == untouched
