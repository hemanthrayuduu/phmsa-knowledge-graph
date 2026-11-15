import re
import zipfile
from collections import Counter

import openpyxl
import pytest
from conftest import TYPE_C_COLUMNS, gt_d_row, hl_d_row, i_row, j_row, make_incident, write_annual

from phmsa_kg import config
from phmsa_kg.ids import material_mileage_iri, mileage_iri
from phmsa_kg.ingest.incidents import ContactDetailsPresent, read_incidents
from phmsa_kg.ingest.mileage import mileage_unit, read_decade_mileage, read_material_mileage, state_code


def test_state_code_and_blank_rows(tmp_path):
    assert state_code("Texas") == "TX" and state_code("OCS-Gulf of America") == "OCS" and state_code(None) is None
    write_annual(tmp_path, 2020, hl=[i_row(1, "Texas", PARTITOTAL="12.5"),  # number stored as text
                                     i_row(None, "Texas", PARTITOTAL=99),  # blank operator: skipped
                                     i_row(1, "Texas", PARTITOTAL=None)])  # blank miles count as 0
    (rec,) = read_decade_mileage([1], years=range(2020, 2021), dirs=(tmp_path, tmp_path))
    assert (rec.state, rec.miles) == ("TX", 12.5)


@pytest.mark.data
def test_read_slice_mileage(raw_dir):
    recs = read_decade_mileage(config.SLICE_OPERATORS)
    assert len(recs) == 563 and sum(r.system == "hl" for r in recs) == 554  # Buckeye also has 9 gas transmission records
    by_key = {r.iri: r.miles for r in recs}
    assert round(by_key[mileage_iri("hl", 30829, 2021, "TX")], 2) == 3305.58
    assert by_key[mileage_iri("hl", 11169, 2010, "MI")] == 839.0


def test_mileage_reader_quarantines_unreadable_numbers(tmp_path):
    write_annual(tmp_path, 2020, hl=[i_row(1, "Texas", PARTITOTAL="1,234.5"),  # thousands separator
                                     i_row(1, "Ohio", PARTITOTAL="n/a")])  # unreadable: quarantined, not silently zero
    quarantine: list[str] = []
    (rec,) = read_decade_mileage([1], years=range(2020, 2021), quarantine=quarantine, dirs=(tmp_path, tmp_path))
    assert (rec.state, rec.miles) == ("TX", 1234.5)
    assert len(quarantine) == 1 and "OH" in quarantine[0]


def test_mileage_rows_that_dont_fit(tmp_path):
    write_annual(tmp_path, 2021, hl=[i_row(1, "Texas", PARTITOTAL=5, REPORT_NUMBER="A", SUPPLEMENTAL_NUMBER=1),
                                     i_row(1, "Texas", PARTITOTAL=5, REPORT_NUMBER="A", SUPPLEMENTAL_NUMBER=2),
                                     i_row(1, "Atlantis", PARTITOTAL=7, REPORT_NUMBER="B")])
    quarantine: list[str] = []
    (rec,) = read_decade_mileage(years=range(2021, 2022), quarantine=quarantine, dirs=(tmp_path, tmp_path))
    assert rec.miles == 5 and len(quarantine) == 2
    assert any("Atlantis" in q for q in quarantine) and any("repeated report A" in q for q in quarantine)
    assert all(q.startswith("mileage ") for q in quarantine)


def test_buckets_fold_and_sum_exactly(tmp_path):
    write_annual(tmp_path, 2020, hl=[i_row(1, "Texas", PARTIPRE20=1.1, PARTI192029=2.2, PARTI193039=3.3, PARTITOTAL=6.6),
                                     i_row(1, "Texas", PARTI195059=0.1, PARTITOTAL=0.1, REPORT_NUMBER="C")])
    (rec,) = read_decade_mileage(years=range(2020, 2021), dirs=(tmp_path, tmp_path))
    assert rec.by_decade == {"pre-1940": pytest.approx(6.6), "1950s": pytest.approx(0.1)}
    assert rec.miles == pytest.approx(6.7)


def test_gathering_types_are_separate_systems(tmp_path):
    write_annual(tmp_path, 2022, gt=[j_row(2, "Texas", PARTJTTOTAL=10, PARTJTONTOTAL=8, PARTJGONCTOTAL=4,
                                           PARTJGOFFTOTAL=3)])
    records = {r.system: r for r in read_decade_mileage(years=range(2022, 2023), dirs=(tmp_path, tmp_path))}
    assert set(records) == {"gt", "gg-c", "gg-offshore"}
    assert (records["gt"].miles, records["gt"].onshore_miles, records["gg-offshore"].onshore_miles) == (10, 8, 0)


def test_annual_report_contact_columns_must_be_empty(tmp_path):
    write_annual(tmp_path, 2020, gt=[j_row(2, "Texas", PARTJTTOTAL=3)])
    path = tmp_path / "annual_gas_transmission_gathering_2020.xlsx"

    def add_people(**cells):  # a row of the workbook's Part N to O sheet, for operator 2's report
        workbook = openpyxl.load_workbook(path)
        people = workbook["GT AR Part N to O"]
        people.append([cells.get(cell.value) for cell in people[3]])  # row 3 is the header
        workbook.save(path)

    add_people(REPORT_NUMBER="2", OPERATOR_ID=2, PARTNPREPNAME=" ")  # blank, as the snapshot has them
    (rec,) = read_decade_mileage(years=range(2020, 2021), dirs=(tmp_path, tmp_path))
    assert rec.miles == 3
    add_people(REPORT_NUMBER="2", OPERATOR_ID=2, PARTNPREPPHONE=7135550100, PARTOPREPSEEMAIL="someone@example.com")
    with pytest.raises(ContactDetailsPresent) as failure:
        read_decade_mileage(years=range(2020, 2021), dirs=(tmp_path, tmp_path))
    assert failure.value.columns == ["annual_gas_transmission_gathering_2020.xlsx PARTNPREPPHONE",
                                     "annual_gas_transmission_gathering_2020.xlsx PARTOPREPSEEMAIL"]
    workbook = openpyxl.load_workbook(path)
    del workbook["GT AR Part N to O"]
    workbook.save(path)
    with pytest.raises(ValueError, match="Part N to O"):  # a workbook whose people can't be checked isn't read
        read_decade_mileage(years=range(2020, 2021), dirs=(tmp_path, tmp_path))


def test_annual_report_contact_columns_are_read_past_the_sheets_stated_size(tmp_path):
    write_annual(tmp_path, 2020, gt=[j_row(2, "Texas", PARTJTTOTAL=3)])
    path = tmp_path / "annual_gas_transmission_gathering_2020.xlsx"
    workbook = openpyxl.load_workbook(path)
    people = workbook["GT AR Part N to O"]
    cells = {"REPORT_NUMBER": "2", "OPERATOR_ID": 2, "PARTNPREPPHONE": 7135550100, "PARTOPREPSEEMAIL": "me@example.com"}
    people.append([cells.get(cell.value) for cell in people[3]])  # row 4, below the header in row 3
    workbook.save(path)
    with zipfile.ZipFile(path) as book:
        members = {name: book.read(name) for name in book.namelist()}
    sheet = next(name for name, xml in members.items() if b"PARTNPREPPHONE" in xml)  # the Part N to O sheet
    # The sheet states a size that ends at the header's column H and at row 3, so the phone and the e-mail are past it.
    members[sheet] = re.sub(rb'<dimension ref="[^"]*"', b'<dimension ref="A1:H3"', members[sheet])
    assert b'<dimension ref="A1:H3"' in members[sheet]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as book:
        for name, xml in members.items():
            book.writestr(name, xml)
    with pytest.raises(ContactDetailsPresent) as failure:
        read_decade_mileage(years=range(2020, 2021), dirs=(tmp_path, tmp_path))
    assert failure.value.columns == ["annual_gas_transmission_gathering_2020.xlsx PARTNPREPPHONE",
                                     "annual_gas_transmission_gathering_2020.xlsx PARTOPREPSEEMAIL"]


def test_incidents_without_a_unit():
    units = {mileage_iri("hl", 1, 2025, "TX"), mileage_iri("gg-c", 1, 2024, "TX")}
    assert mileage_unit(make_incident("hl", line_pipe=True, year=2026, state="TX"), units) == mileage_iri("hl", 1, 2025, "TX")
    assert mileage_unit(make_incident("ungs", line_pipe=True, year=2024, state="TX"), units) is None
    assert mileage_unit(make_incident("gg", gathering_type=None, line_pipe=True, year=2024, state="TX"), units) is None
    assert mileage_unit(make_incident("gg", gathering_type="c", line_pipe=True, year=2024, state="TX"), units) == mileage_iri("gg-c", 1, 2024, "TX")
    assert mileage_unit(make_incident("hl", line_pipe=False, year=2025, state="TX"), units) is None


@pytest.mark.data
def test_read_all_mileage(raw_dir):
    decade = read_decade_mileage()
    assert Counter(r.system for r in decade) == {"gt": 24145, "hl": 15429, "gg-a": 5001, "gg-b": 3271, "gg-c": 2034, "gg-offshore": 1057}
    by_key = {r.iri: r for r in decade}
    assert by_key[mileage_iri("hl", 30829, 2021, "TX")].miles == pytest.approx(3305.58)
    assert by_key[mileage_iri("hl", 11169, 2010, "MI")].miles == pytest.approx(839)
    incidents = read_incidents(config.INCIDENT_FILES["hl"][0], "hl")[0] + read_incidents(config.INCIDENT_FILES["gt"][0], "gt")[0]
    assert sum(mileage_unit(i, set(by_key)) is not None for i in incidents if i.line_pipe) == 2794


def test_material_rows_that_dont_fit(tmp_path):
    write_annual(tmp_path, 2021, gt_d=[gt_d_row(2, PARTDTTOTAL=4)], gt_d_without=TYPE_C_COLUMNS)
    read_material_mileage(years=range(2021, 2022), dirs=(tmp_path, tmp_path))  # Type C may be absent before 2022
    write_annual(tmp_path, 2022, gt_d=[gt_d_row(2, PARTDTTOTAL=4)], gt_d_without=TYPE_C_COLUMNS)
    with pytest.raises(ValueError, match="no column PARTDGONCTOTAL, PARTDGONTCC,"):  # but not from 2022
        read_material_mileage(years=range(2022, 2023), dirs=(tmp_path, tmp_path))


def test_material_miles_by_system_and_year(tmp_path):
    write_annual(tmp_path, 2020,
                 hl_d=[hl_d_row(1, PARTDTOTALMILES=10, PARTDONTOTAL=9, PARTDONCPB=4, PARTDONCUP=3, PARTDONCUO=2),
                       hl_d_row(1, PARTDTOTALMILES=1, PARTDONTOTAL=1, PARTDONCPB=1, REPORT_NUMBER="B")],
                 gt_d=[gt_d_row(2, PARTDTTOTAL=8, PARTDTONTOTAL=8, PARTDTONCPC=5, PARTDTONCI=3, PARTDGONCTOTAL=2,
                                PARTDGONTCCUB=2, PARTDGOFFTOTAL=6, PARTDGONATOTAL=0)])
    found = {r.iri: r for r in read_material_mileage(years=range(2020, 2021), dirs=(tmp_path, tmp_path))}
    assert set(found) == {material_mileage_iri("hl", 1, 2020), material_mileage_iri("gt", 2, 2020),
                          material_mileage_iri("gg-c", 2, 2020), material_mileage_iri("gg-offshore", 2, 2020)}
    hl = found[material_mileage_iri("hl", 1, 2020)]
    assert (hl.miles, hl.onshore_miles, hl.reports) == (11, 10, ["1", "B"])
    assert hl.by_material == {"steel-cp-bare": 5, "plastic": 3, "other": 2}
    assert found[material_mileage_iri("gt", 2, 2020)].by_material == {"steel-cp-coated": 5, "cast-iron": 3}
    gg_c = found[material_mileage_iri("gg-c", 2, 2020)]
    assert gg_c.by_material == {"steel-unprotected-bare": 2} and found[material_mileage_iri("gg-offshore", 2, 2020)].onshore_miles == 0


@pytest.mark.data
def test_read_all_material_mileage(raw_dir):
    material = read_material_mileage()
    assert Counter(r.system for r in material) == {"gt": 16536, "hl": 7817, "gg-a": 3914, "gg-b": 2723, "gg-c": 1424, "gg-offshore": 800}
    assert len(material) == 33214


def test_a_report_year_that_is_not_a_year_is_set_aside_not_fatal(tmp_path):
    write_annual(tmp_path, 2020, hl=[i_row(1, "Texas", PARTITOTAL=4), i_row(1, "Ohio", PARTITOTAL=5, REPORT_YEAR=99999,
                                                                           REPORT_NUMBER="B")])
    quarantine: list[str] = []
    names: list = []
    (rec,) = read_decade_mileage([1], years=range(2020, 2021), quarantine=quarantine, names=names,
                                 dirs=(tmp_path, tmp_path))
    assert (rec.state, rec.miles) == ("TX", 4) and len(names) == 1
    assert len(quarantine) == 1 and quarantine[0].startswith("mileage ") and "99999" in quarantine[0]


def test_data_rows_are_read_past_the_sheets_stated_size(tmp_path):
    write_annual(tmp_path, 2020, hl=[i_row(1, "Texas", PARTITOTAL=4), i_row(1, "Ohio", PARTITOTAL=5, REPORT_NUMBER="B")])
    path = tmp_path / "annual_hazardous_liquid_2020.xlsx"
    with zipfile.ZipFile(path) as book:
        members = {name: book.read(name) for name in book.namelist()}
    sheet = next(name for name, xml in members.items() if b"PARTITOTAL" in xml)
    members[sheet] = re.sub(rb'<dimension ref="[^"]*"', b'<dimension ref="A1:BZ3"', members[sheet])  # stops at the header
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as book:
        for name, xml in members.items():
            book.writestr(name, xml)
    recs = read_decade_mileage([1], years=range(2020, 2021), dirs=(tmp_path, tmp_path))
    assert sorted((r.state, r.miles) for r in recs) == [("OH", 5), ("TX", 4)]


def test_a_contact_sheet_without_prep_columns_is_refused(tmp_path):
    write_annual(tmp_path, 2020, gt=[j_row(2, "Texas", PARTJTTOTAL=3)])
    path = tmp_path / "annual_gas_transmission_gathering_2020.xlsx"
    workbook = openpyxl.load_workbook(path)
    people = workbook["GT AR Part N to O"]
    for cell in people[3]:  # the header row: no column starts PARTNPREP or PARTOPREPSE any more
        if cell.value and str(cell.value).startswith(("PARTNPREP", "PARTOPREPSE")):
            cell.value = "SOMETHINGELSE"
    workbook.save(path)
    with pytest.raises(ValueError, match="no .*Part N to O.* sheet with PARTNPREP or PARTOPREPSE columns"):
        read_decade_mileage(years=range(2020, 2021), dirs=(tmp_path, tmp_path))
