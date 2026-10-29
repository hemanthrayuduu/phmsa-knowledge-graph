import json
from datetime import date
from types import SimpleNamespace

import pytest
import yaml

from phmsa_kg import config
from phmsa_kg.agents.brief import BriefDraft, RankedUnit, RuleToCheck, check_citations
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.agents.tools import DomainTools
from phmsa_kg.facts.models import AllegedViolation, Case, Section
from phmsa_kg.ids import case_iri, incident_iri, operator_iri, risk_iri, section_iri, violation_iri
from phmsa_kg.load.neo4j_loader import load, save_assessments, to_rows

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())


class EmptyDriver:
    """A driver whose every query returns no rows, as when the graph holds nothing that was asked for."""

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute_read(self, work):
        return work(self)

    def run(self, *args, **kwargs):
        return SimpleNamespace(data=list)


def test_an_unknown_section_is_not_found_and_backs_no_rule():
    tools = DomainTools(EmptyDriver(), EvidenceLedger("test-build"))

    item = tools.section_text("195.999(b)")

    assert item["values"] == {"found": False}  # the number asked for stays in the arguments only
    assert item["arguments"] == {"section": "195.999"} and item["sources"] == []
    unit = RankedUnit(rank=1, operator="1", operator_name="A CO", reasons=[],
                      rules_to_check=[RuleToCheck(section="195.999", why="the operator must comply",
                                                  evidence=[item["evidence_id"]])])
    tools.ledger.record("rank_operators", {}, {"units": [{"rank": 1, "operator_id": 1, "operator": "A CO"}]}, [])
    failures = check_citations(BriefDraft(question="q", ranking=[unit], caveats=[]), tools.ledger)
    assert len(failures) == 1 and "rank 1 rule 1" in failures[0] and "195.999" in failures[0]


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
    section = tools.section_text("195.452")["values"]
    assert section["found"] is True and section["title"] == title
    assert tools.section_text("195.999")["values"] == {"found": False}
    assert tools.assessment_count("MI", "hl") == 0  # nothing has been ranked in this database
    save_assessments(neo4j_driver, [{
        "iri": risk_iri("risk-test", date(2026, 8, 31), "hl", 11169, "MI"), "operator": operator_iri(11169),
        "system": "hl", "state": "MI", "operator_id": 11169, "as_of": date(2026, 8, 31), "rank": 1, "score": 3.5,
        "top_factors": ["shrunk_sig_rate"], "model_version": "risk-test", "miles": 500.0, "sig_count": 2,
        "sig_rate": 0.4, "enforcement_rate": 0.0}])
    assert tools.assessment_count("mi", "HL") == 1 and tools.assessment_count("MI", "gt") == 0
    top = tools.rank_operators("MI", "hl")["values"]["units"]
    assert [(unit["rank"], unit["operator_id"]) for unit in top] == [(1, 11169)]
