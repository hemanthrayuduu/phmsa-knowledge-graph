from datetime import date

import pytest
from rdflib import URIRef

from phmsa_kg import config
from phmsa_kg.facts.models import FactSet, Incident
from phmsa_kg.facts.rdf import KG, to_graph
from phmsa_kg.ids import incident_iri, operator_iri
from phmsa_kg.ingest.incidents import read_incidents
from phmsa_kg.validate.gate import GateFailed, apply_rules, run_gate, significance

RULES, SHAPES = config.RULES_FILE, config.SHAPES_FILE


def test_marshall_reasons_and_gate(tiny_facts):  # Marshall's values: cost 459905574.85, 20082 bbl crude
    g = apply_rules(to_graph(tiny_facts), RULES)
    assert significance(g)[incident_iri("hl", "20100181")] == [
        "at least 50 barrels of another liquid", "cost of at least $50,000 in 1984 dollars"]
    assert incident_iri("hl", "20990001") not in significance(g)
    run_gate(g, SHAPES)  # conforms: no exception


def test_gas_fire_alone_isnt_significant(tiny_facts):
    gas = Incident(iri=incident_iri("gt", "20990020"), file="gt", system="gt", report_number="20990020",
                   operator_iri=operator_iri(11169), date=date(2020, 1, 1), state="TX", line_pipe=True,
                   cause_iri=tiny_facts.incidents[0].cause_iri, fatalities=0, injuries=0, cost_1984=1000.0,
                   barrels=None, hvl=False, fire=True, explosion=True, phmsa_significant_flag=False)
    facts = tiny_facts.model_copy(deep=True)
    facts.incidents.append(gas)
    assert gas.iri not in significance(apply_rules(to_graph(facts), RULES))


def test_gate_fails_without_operator(tiny_facts):
    g = to_graph(tiny_facts)
    g.remove((URIRef(incident_iri("hl", "20100181")), KG.reportedBy, None))
    with pytest.raises(GateFailed):
        run_gate(g, SHAPES)


def test_rule_ignores_answer_key(tiny_facts):
    flipped = tiny_facts.model_copy(deep=True)
    for i in flipped.incidents:
        i.phmsa_significant_flag = not i.phmsa_significant_flag
    assert significance(apply_rules(to_graph(flipped), RULES)) == significance(apply_rules(to_graph(tiny_facts), RULES))


@pytest.mark.data
def test_rule_matches_phmsa_on_slice(raw_dir):
    incidents, operators, causes = read_incidents(config.INCIDENT_FILES["hl"][0], "hl", config.SLICE_OPERATORS)
    sig = significance(apply_rules(to_graph(FactSet(operators=operators, causes=causes, incidents=incidents)), RULES))
    assert {i.iri for i in incidents if i.phmsa_significant_flag} == set(sig)  # 263 of 263
