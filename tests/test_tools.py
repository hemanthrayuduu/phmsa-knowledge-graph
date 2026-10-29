import json
from datetime import date

import pytest
import yaml

from phmsa_kg import config
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.agents.tools import DomainTools
from phmsa_kg.facts.models import AllegedViolation, Case, Section
from phmsa_kg.ids import case_iri, incident_iri, operator_iri, section_iri, violation_iri
from phmsa_kg.load.neo4j_loader import load, to_rows

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())


@pytest.mark.neo4j
def test_tools_return_evidence(neo4j_driver, tiny_facts):
    marshall = incident_iri("hl", "20100181")
    title = "Pipeline integrity management in high consequence areas"
    facts = tiny_facts.model_copy(deep=True)
    facts.sections.append(Section(iri=section_iri("195.452"), number="195.452", part=195, title=title, subpart="F",
                                  subpart_title="Subpart F - Operation and Maintenance", text="Each operator must..."))
    facts.cases.append(Case(
        iri=case_iri("32011001"), cpf="32011001", operator_iri=operator_iri(11169),
        case_type="Notice of Probable Violation", opened=date(2011, 3, 1), proposed_penalty=1000.0, names=[marshall],
        violations=[AllegedViolation(iri=violation_iri("32011001", "195.452(b)"), case_iri=case_iri("32011001"),
                                     citation="195.452(b)", section_number="195.452", paragraph="(b)",
                                     category_iri=None)]))
    nodes, rels = to_rows(facts, {marshall: ["cost of at least $50,000 in 1984 dollars"]}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    tools = DomainTools(neo4j_driver, EvidenceLedger("test-build"))

    profile = tools.operator_profile(11169, "MI", "hl")
    assert marshall in profile["sources"]
    assert "phmsa_significant_flag" not in json.dumps(profile["values"])
    assert tools.section_text("195.452")["values"]["title"] == title
