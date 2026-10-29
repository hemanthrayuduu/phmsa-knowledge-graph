from collections import Counter
from datetime import date

import pytest
from conftest import gas_row, hl_row, write_incident_sheet

from phmsa_kg import config
from phmsa_kg.ids import cause_iri, incident_iri
from phmsa_kg.ingest.incidents import ContactDetailsPresent, is_hvl, read_incidents, total_barrels


def test_helpers():
    assert is_hvl("HVL OR OTHER FLAMMABLE OR TOXIC FLUID WHICH IS A GAS AT AMBIENT CONDITIONS")
    assert not is_hvl("REFINED AND/OR PETROLEUM PRODUCT (NON-HVL) WHICH IS A LIQUID AT AMBIENT CONDITIONS")
    assert total_barrels("20082", None) == 20082.0 and total_barrels(None, None) == 0.0


@pytest.mark.data
def test_read_slice_incidents(raw_dir):
    incidents, operators, causes = read_incidents(config.INCIDENT_FILES["hl"][0], "hl", config.SLICE_OPERATORS)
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
    rows = [hl_row("20200001", TOTAL_COST_IN84="1,234"),  # number written with a comma
            hl_row("20200002", OPERATOR_ID=""),  # blank operator: not ours, no crash
            hl_row("20200003", LOCAL_DATETIME=""),  # blank date: quarantined
            hl_row("20200004", CAUSE="")]  # blank cause: quarantined
    path = write_incident_sheet(tmp_path, "hl2010toPresent", rows)
    quarantine: list[str] = []
    incidents, operators, _ = read_incidents(path, "hl", [1], quarantine=quarantine)
    assert [i.report_number for i in incidents] == ["20200001"] and incidents[0].cost_1984 == 1234.0
    assert len(quarantine) == 2 and "20200003" in quarantine[0] and "20200004" in quarantine[1]
    assert [o.operator_id for o in operators] == [1]


def test_gas_fields(tmp_path):
    path = write_incident_sheet(tmp_path, "gtggungs2010toPresent", [
        gas_row("20990010", SYSTEM_TYPE="GG (Gas Gathering)", PIPELINE_FUNCTION="TYPE C GATHERING",
                INSTALLATION_YEAR="UNKNOWN", TOTAL_COST_IN84="1,234.5"),
        gas_row("20990011", SYSTEM_TYPE="UNGS (Underground Natural Gas Storage)",
                PIPELINE_FUNCTION="TRANSMISSION IN STORAGE FIELD")])
    (gathering, storage), _, _ = read_incidents(path, "gt")
    assert (gathering.system, gathering.gathering_type, gathering.installation_year, gathering.cost_1984) == (
        "gg", "c", None, 1234.5)
    assert (storage.system, storage.gathering_type, storage.barrels, storage.iri) == (
        "ungs", None, None, incident_iri("gt", "20990011"))


def test_contact_details_stop_the_build(tmp_path):
    path = write_incident_sheet(tmp_path, "hl2010toPresent", [hl_row("20990012", PREPARER_EMAIL="someone@example.com")])
    with pytest.raises(ContactDetailsPresent) as failure:
        read_incidents(path, "hl")
    assert failure.value.columns == ["PREPARER_EMAIL"]


@pytest.mark.data
def test_read_every_incident(raw_dir):
    hl = read_incidents(config.INCIDENT_FILES["hl"][0], "hl")[0]
    gas = read_incidents(config.INCIDENT_FILES["gt"][0], "gt")[0]
    assert (len(hl), len(gas)) == (6009, 2053)
    assert Counter(i.system for i in gas) == {"gt": 1804, "gg": 218, "ungs": 31}
    assert Counter(i.gathering_type for i in gas if i.system == "gg") == {"c": 109, "offshore": 79, "a": 23, "b": 7}
    assert sum(i.line_pipe for i in hl + gas) == 2822
    san_bruno = next(i for i in gas if i.report_number == "20100070")
    assert (san_bruno.fatalities, san_bruno.injuries, round(san_bruno.cost_1984, 2)) == (8, 51, 305540288.61)
