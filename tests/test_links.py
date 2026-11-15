import json
from decimal import Decimal

from phmsa_kg.validate.links import PROFILE_RATES, Rate, accept_links, check_links, link_rates


def test_link_gate_allows_half_a_point():
    baselines = {"citation_to_section": {"value": "0.9900"}}

    def rate(n):
        return {"citation_to_section": Rate(name="citation_to_section", numerator=n, denominator=10000)}

    assert check_links(rate(9851), baselines) == []
    assert check_links(rate(9849), baselines) == [
        "citation_to_section: 98.49% is more than 0.5 points below its baseline 99.00%"]


def test_link_rates_on_tiny_facts(tiny_facts_with_cases):
    rates = link_rates(tiny_facts_with_cases)
    assert list(rates) == list(PROFILE_RATES)  # all eight
    assert (rates["citation_to_section"].numerator, rates["citation_to_section"].denominator) == (2, 3)
    assert (rates["incident_to_mileage"].numerator, rates["incident_to_mileage"].denominator) == (0, 2)
    assert (rates["case_to_reporting_operator"].numerator, rates["case_to_reporting_operator"].denominator) == (0, 1)
    assert rates["citation_to_section"].value == Decimal(2) / Decimal(3)


def test_accept_links_writes_the_baselines(tmp_path, tiny_facts_with_cases):
    build_dir = tmp_path / "all-20260101T000000Z"
    build_dir.mkdir()
    rates = link_rates(tiny_facts_with_cases)
    (build_dir / "links.json").write_text(json.dumps({n: r.model_dump(mode="json") for n, r in rates.items()}))
    target = tmp_path / "link-baselines.json"
    accept_links(build_dir, target, "first")
    saved = json.loads(target.read_text())
    assert saved["citation_to_section"]["build"] == build_dir.name and saved["citation_to_section"]["note"] == "first"
    assert check_links(rates, saved) == []


def test_link_gate_fails_a_rate_with_nothing_to_measure():
    baselines = {"case_to_incident": {"value": "0.6517"}}
    nothing = {"case_to_incident": Rate(name="case_to_incident", numerator=0, denominator=0)}
    assert check_links(nothing, baselines) == ["case_to_incident: nothing to measure, against its baseline 65.17%"]


def test_link_rates_numerators(tiny_facts_with_cases):
    from phmsa_kg.facts.models import AllegedViolation, Case
    from phmsa_kg.ids import case_iri, violation_iri

    facts = tiny_facts_with_cases.model_copy(deep=True)
    first = facts.cases[0]
    first.names, first.reports_named = [i.iri for i in facts.incidents], 3  # three reports named, two found
    cpf = "3-2021-5002"
    facts.cases.append(Case(iri=case_iri(cpf), cpf=cpf, operator_iri=first.operator_iri, case_type="Notice",
                            opened=first.opened, reports_named=1, names=[]))  # one named, none found
    v_exact = first.violations[0]
    v_exact.paragraph_exact, v_exact.category_iri, v_exact.version_iri = True, "urn:category", "urn:version"
    other_part = AllegedViolation(iri=violation_iri(cpf, "191.5"), case_iri=first.iri, citation="191.5",
                                  section_number="191.5", paragraph=None, category_iri="urn:category")
    first.violations.append(other_part)  # a Part 191 rule with no section in the facts
    rates = {name: (rate.numerator, rate.denominator) for name, rate in link_rates(facts).items()}
    assert rates["case_to_incident"] == (2, 4)  # 2 resolved of 3 + 1 named
    assert rates["citation_to_section"] == (2, 4)  # 195.452 and 195.402 are known; the statute and 191.5 are not
    assert rates["citation_to_paragraph"] == (1, 2)  # Parts 192 and 195 only: v_exact, not v_loose
    assert rates["citation_to_category"] == (2, 4)  # v_exact and 191.5
    assert rates["citation_to_version"] == (1, 2)  # of the two whose section is known
