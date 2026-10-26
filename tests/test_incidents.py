from datetime import date

import pandas as pd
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


def test_incident_reader_skips_blank_cells(tmp_path):
    from phmsa_kg.ingest.incidents import COLUMNS

    base = {c: "" for c in COLUMNS} | {
        "OPERATOR_ID": "1", "NAME": "A CO", "LOCAL_DATETIME": "2020-01-02 03:04:05", "ONSHORE_STATE_ABBREVIATION": "TX",
        "SYSTEM_PART_INVOLVED": "ONSHORE PIPELINE, INCLUDING VALVE SITES", "CAUSE": "CORROSION FAILURE",
        "CAUSE_DETAILS": "INTERNAL CORROSION", "FATAL": "0", "INJURE": "0", "UNINTENTIONAL_RELEASE_BBLS": "10",
        "IGNITE_IND": "NO", "EXPLODE_IND": "NO", "COMMODITY_RELEASED_TYPE": "CRUDE OIL", "SIGNIFICANT": "NO"}
    rows = [base | {"REPORT_NUMBER": "20200001", "TOTAL_COST_IN84": "1,234"},  # number written with a comma
            base | {"REPORT_NUMBER": "20200002", "OPERATOR_ID": ""},  # blank operator: not ours, no crash
            base | {"REPORT_NUMBER": "20200003", "LOCAL_DATETIME": ""},  # blank date: quarantined
            base | {"REPORT_NUMBER": "20200004", "CAUSE": ""}]  # blank cause: quarantined
    path = tmp_path / "hl.xlsx"
    pd.DataFrame(rows, columns=COLUMNS).to_excel(path, sheet_name=config.INCIDENT_SHEET, index=False)
    quarantine: list[str] = []
    incidents, operators, _ = read_incidents(path, [1], quarantine=quarantine)
    assert [i.report_number for i in incidents] == ["20200001"] and incidents[0].cost_1984 == 1234.0
    assert len(quarantine) == 2 and "20200003" in quarantine[0] and "20200004" in quarantine[1]
    assert [o.operator_id for o in operators] == [1]
