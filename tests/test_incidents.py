from datetime import date

import pytest

from phmsa_kg import config
from phmsa_kg.ids import cause_iri, incident_iri
from phmsa_kg.ingest.incidents import is_hvl, read_incidents, total_barrels


def test_helpers():
    assert is_hvl("HVL OR OTHER FLAMMABLE OR TOXIC FLUID WHICH IS A GAS AT AMBIENT CONDITIONS")
    assert not is_hvl("REFINED AND/OR PETROLEUM PRODUCT (NON-HVL) WHICH IS A LIQUID AT AMBIENT CONDITIONS")
    assert total_barrels("20082", None) == 20082.0 and total_barrels(None, None) == 0.0


@pytest.mark.data
def test_read_slice_incidents(raw_dir):
    incidents, operators, causes = read_incidents(config.INCIDENT_FILE, config.SLICE_OPERATORS)
    assert len(incidents) == 803 and len(operators) == 4
    assert sum(i.phmsa_significant_flag for i in incidents) == 263
    assert sum(i.line_pipe for i in incidents) == 158
    m = next(i for i in incidents if i.report_number == "20100181")
    assert m.iri == incident_iri("hl", "20100181") and m.date == date(2010, 7, 25) and m.state == "MI"
    assert m.cause_iri == cause_iri("MATERIAL FAILURE OF PIPE OR WELD", "ENVIRONMENTAL CRACKING-RELATED")
    assert m.barrels == 20082.0 and round(m.cost_1984, 2) == 459905574.85 and not m.hvl
    cat = next(c for c in causes if c.iri == cause_iri("CORROSION FAILURE"))
    assert cat.broader_iri is None
