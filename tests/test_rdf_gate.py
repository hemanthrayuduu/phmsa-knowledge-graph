from datetime import date

import pyshacl
import pytest
from rdflib import Graph, URIRef

from phmsa_kg import config
from phmsa_kg.facts.models import FactSet, Incident
from phmsa_kg.facts.rdf import KG, to_graph
from phmsa_kg.ids import incident_iri, operator_iri
from phmsa_kg.ingest.incidents import read_incidents
from phmsa_kg.validate.gate import GateFailed, apply_rules, run_gate, significance

RULES, SHAPES = config.RULES_FILE, config.SHAPES_FILE
RULE = """@prefix kg: <https://hemanthrayuduu.github.io/phmsa-knowledge-graph/ontology#> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
kg:Rules a sh:NodeShape ; {target} ;
    sh:rule [ a sh:SPARQLRule ; {option}
              sh:construct "CONSTRUCT {{ $this kg:significant true . }} WHERE {{ $this kg:fatalities ?n }}" ] .
"""  # one SHACL-AF rule: a target, and an option of the rule
RULE_WITH_CONDITION = RULE.format(target="sh:targetClass kg:Incident", option="sh:condition kg:Rules ;")


def test_rules_once_per_rule_match_pyshacl(tiny_facts):
    leak = tiny_facts.incidents[1]  # significant by no rule

    def like_leak(report: str, file: str = "hl", **values) -> Incident:
        gas = {"system": "gt", "barrels": None} if file == "gt" else {}
        return leak.model_copy(update={"iri": incident_iri(file, report), "file": file, "report_number": report}
                               | gas | values)

    facts = tiny_facts.model_copy(deep=True)
    facts.incidents += [like_leak("20990002", hvl=True, barrels=5.0), like_leak("20990003", hvl=True, barrels=4.9),
                        like_leak("20990004", fire=True), like_leak("20990005", explosion=True),
                        like_leak("20990006", injuries=1), like_leak("20990007", fatalities=1),
                        like_leak("20990008", "gt", cost_1984=50000.0), like_leak("20990009", "gt", fire=True)]
    ours = apply_rules(to_graph(facts), RULES)
    reference = pyshacl.shacl_rules(to_graph(facts), shacl_graph=Graph().parse(RULES), advanced=True)
    assert set(ours) == set(reference.triples((None, None, None)))  # pyshacl's Dataset iterates as quads


@pytest.mark.parametrize("rules", [RULE_WITH_CONDITION,
                                   RULE.format(target="sh:targetClass kg:Incident", option="sh:order 1 ;"),
                                   RULE.format(target="sh:targetSubjectsOf kg:fatalities", option="")])
def test_rules_the_executor_cannot_run_are_refused(tmp_path, rules):
    (tmp_path / "rules.ttl").write_text(rules)
    with pytest.raises(NotImplementedError):
        apply_rules(Graph(), tmp_path / "rules.ttl")


@pytest.mark.parametrize("construct", [
    "CONSTRUCT { $this kg:significant true . } WHERE { { SELECT ?n { ?x kg:fatalities ?n } } $this kg:fatalities ?n }",
    "CONSTRUCT { $this kg:significant true . } WHERE { $this kg:fatalities ?n FILTER NOT EXISTS { ?o kg:fatalities ?n } }",
    "CONSTRUCT { $this kg:significant true . } WHERE { $this kg:fatalities ?n FILTER EXISTS { ?o kg:fatalities ?n } }"])
def test_rules_with_a_subquery_or_a_not_exists_block_are_refused(tmp_path, construct):
    rule = RULE.format(target="sh:targetClass kg:Incident", option="").replace(
        "CONSTRUCT { $this kg:significant true . } WHERE { $this kg:fatalities ?n }", construct)
    assert construct in rule
    (tmp_path / "rules.ttl").write_text(rule)
    with pytest.raises(NotImplementedError):
        apply_rules(Graph(), tmp_path / "rules.ttl")


def test_the_owl_class_uses_the_rules_thresholds():
    from rdflib import XSD  # not at module level, where pytest's fixture scan makes rdflib warn about XSD

    facets = {str(o) for s, p, o in Graph().parse(config.ONTOLOGY_FILE) if p in (XSD.minInclusive, XSD.minExclusive)}
    assert facets == {"0", "5", "50", "50000"}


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


def test_a_version_of_a_non_section_fails_the_gate(tiny_facts_with_cases):
    from datetime import date

    from phmsa_kg.facts.models import SectionVersion
    from phmsa_kg.ids import version_iri

    facts = tiny_facts_with_cases.model_copy(deep=True)
    facts.versions = [SectionVersion(iri=version_iri("195.402", date(2020, 1, 1)), section_number="195.402",
                                     in_force_from=date(2020, 1, 1), substantive=True, removed=False)]
    run_gate(to_graph(facts), SHAPES)  # a version of a section conforms
    graph = to_graph(facts)
    graph.set((URIRef(facts.versions[0].iri), KG.versionOf, URIRef(facts.operators[0].iri)))  # an operator, not a section
    with pytest.raises(GateFailed):
        run_gate(graph, SHAPES)
