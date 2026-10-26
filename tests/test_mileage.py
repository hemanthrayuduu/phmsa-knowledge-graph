import openpyxl
import pytest

from phmsa_kg import config
from phmsa_kg.ids import operator_iri
from phmsa_kg.ingest.mileage import read_decade_mileage, state_code


def test_state_code_and_blank_rows(tmp_path):
    assert state_code("Texas") == "TX" and state_code("OCS-Gulf of America") == "OCS" and state_code(None) is None
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "HL AR Part I"
    ws.append(["REPORT_YEAR", "OPERATOR_ID", "STATE_NAME", "PARTITOTAL"])
    ws.append([2020, 1, "Texas", "12.5"])  # number stored as text
    ws.append([2020, None, "Texas", 99])  # blank operator: skipped
    ws.append([2020, 1, "Texas", None])  # blank miles count as 0
    wb.save(tmp_path / "annual_hazardous_liquid_2020.xlsx")
    (rec,) = read_decade_mileage(tmp_path, [1], years=range(2020, 2021))
    assert (rec.state, rec.miles) == ("TX", 12.5)


@pytest.mark.data
def test_read_slice_mileage(raw_dir):
    recs = read_decade_mileage(config.ANNUAL_HL_DIR, config.SLICE_OPERATORS)
    assert len(recs) == 554
    by_key = {(r.operator_iri, r.year, r.state): r.miles for r in recs}
    assert round(by_key[(operator_iri(30829), 2021, "TX")], 2) == 3305.58
    assert by_key[(operator_iri(11169), 2010, "MI")] == 839.0


def test_mileage_reader_quarantines_unreadable_numbers(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "HL AR Part I"
    ws.append(["REPORT_YEAR", "OPERATOR_ID", "STATE_NAME", "PARTITOTAL"])
    ws.append([2020, 1, "Texas", "1,234.5"])  # thousands separator
    ws.append([2020, 1, "Ohio", "n/a"])  # unreadable: quarantined, not silently zero
    wb.save(tmp_path / "annual_hazardous_liquid_2020.xlsx")
    quarantine: list[str] = []
    (rec,) = read_decade_mileage(tmp_path, [1], years=range(2020, 2021), quarantine=quarantine)
    assert (rec.state, rec.miles) == ("TX", 1234.5)
    assert len(quarantine) == 1 and "OH" in quarantine[0]
