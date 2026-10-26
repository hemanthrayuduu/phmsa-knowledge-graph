from phmsa_kg import config
from phmsa_kg.ids import (
    case_iri,
    category_iri,
    cause_iri,
    incident_iri,
    mileage_iri,
    operator_iri,
    scheme_iri,
    section_iri,
    slug,
    violation_iri,
)

I = config.ID


def test_iris():
    assert slug("Operation and/or Maintenance") == "operation-and-or-maintenance"
    assert operator_iri(11169) == I + "operator/11169"
    assert incident_iri("hl", "20100181") == I + "incident/hl/20100181"
    assert case_iri("320125013") == I + "case/320125013"
    assert violation_iri("42026020NOPV", "195.402(c)(3)") == I + "case/42026020NOPV/violation/195.402-c-3"
    assert violation_iri("1", "49 U.S.C. 60118") == I + "case/1/violation/49-u-s-c-60118"
    assert section_iri("195.452") == I + "cfr/49/195.452"
    assert cause_iri("CORROSION FAILURE") == I + "cause/corrosion-failure"
    assert cause_iri("CORROSION FAILURE", "EXTERNAL CORROSION") == I + "cause/corrosion-failure/external-corrosion"
    assert category_iri("Integrity Management") == I + "violation-category/integrity-management"
    assert mileage_iri("hl", 30829, 2021, "TX") == I + "mileage/hl/30829/2021/TX"
    assert scheme_iri("cause") == I + "scheme/cause"
