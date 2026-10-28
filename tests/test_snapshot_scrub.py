import zipfile

import openpyxl
import pytest

from phmsa_kg.snapshot.scrub import (
    ScrubIncomplete,
    changed_cells,
    check_privacy,
    find_names,
    scrub_text,
    scrub_workbook,
)


def test_find_then_scrub_reviewed_names():
    text = "SPOKE WITH MR. DOE AND DR SMITH NEAR 12 OAK DR AND MS JONES"
    hits = find_names([("raw/x.xlsx", "20200001", text)])
    assert [h.match for h in hits] == [
        "MR. DOE", "DR SMITH", "DR AND", "MS JONES"]  # "DR AND" is why the list is reviewed
    assert scrub_text(text, ["MR. DOE", "DR SMITH", "MS JONES"]) == (
        "SPOKE WITH [NAME] AND [NAME] NEAR 12 OAK DR AND [NAME]")


def test_scrub_workbook_changes_only_the_named_cells(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "incidents"
    ws.append(["REPORT_NUMBER", "NARRATIVE", "OTHER"])
    ws.append(["20200001", "CALLED MR. DOE", "SAME"])
    ws.append(["20200002", "NO NAMES", "SAME"])
    wb.save(tmp_path / "in.xlsx")
    assert scrub_workbook(tmp_path / "in.xlsx", tmp_path / "out.xlsx", "incidents", "REPORT_NUMBER", "NARRATIVE",
                          {"20200001": ["MR. DOE"]}) == 1
    assert changed_cells(tmp_path / "in.xlsx", tmp_path / "out.xlsx", "incidents") == {"B2"}
    assert openpyxl.load_workbook(tmp_path / "out.xlsx")["incidents"]["B2"].value == "CALLED [NAME]"


MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELATIONSHIPS = "http://schemas.openxmlformats.org/package/2006/relationships"
DOCUMENT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
SPREADSHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml"


def shared_string_workbook(path, rows):
    """A workbook whose cells are all shared strings, as Excel writes them (openpyxl writes inline strings)."""
    strings = list(dict.fromkeys(value for row in rows for value in row))
    cells = "".join(f'<row r="{r}">' + "".join(f'<c r="{"ABC"[c]}{r}" t="s"><v>{strings.index(value)}</v></c>'
                                            for c, value in enumerate(row)) + "</row>"
                    for r, row in enumerate(rows, start=1))
    parts = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                               '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
                               'relationships+xml"/>'
                               f'<Override PartName="/xl/workbook.xml" ContentType="{SPREADSHEET}.sheet.main+xml"/>'
                               f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{SPREADSHEET}.worksheet'
                               f'+xml"/><Override PartName="/xl/sharedStrings.xml" ContentType="{SPREADSHEET}.'
                               'sharedStrings+xml"/></Types>',
        "_rels/.rels": f'<Relationships xmlns="{RELATIONSHIPS}"><Relationship Id="rId1" '
                       f'Type="{DOCUMENT}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<workbook xmlns="{MAIN}" xmlns:r="{DOCUMENT}"><sheets>'
                           '<sheet name="incidents" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{RELATIONSHIPS}">'
                                      f'<Relationship Id="rId1" Type="{DOCUMENT}/worksheet" '
                                      'Target="worksheets/sheet1.xml"/>'
                                      f'<Relationship Id="rId2" Type="{DOCUMENT}/sharedStrings" '
                                      'Target="sharedStrings.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{MAIN}"><sheetData>{cells}</sheetData></worksheet>',
        "xl/sharedStrings.xml": f'<sst xmlns="{MAIN}" count="{sum(map(len, rows))}" uniqueCount="{len(strings)}">'
                                + "".join(f"<si><t>{value}</t></si>" for value in strings) + "</sst>",
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as book:
        for name, text in parts.items():
            book.writestr(name, text)


def test_scrub_workbook_copies_a_shared_string_another_cell_still_uses(tmp_path):
    shared_string_workbook(tmp_path / "in.xlsx", [
        ["REPORT_NUMBER", "NARRATIVE", "OTHER"],
        ["20200001", "CALLED MR. DOE", "SAME"],  # the narrative's string is its own: rewritten where it stands
        ["20200002", "MET MS. DIAZ", "MET MS. DIAZ"],  # shared with C3, which must keep it
        ["20200003", "NO NAMES", "SAME"]])
    spans = {"20200001": ["MR. DOE"], "20200002": ["MS. DIAZ"]}
    assert scrub_workbook(tmp_path / "in.xlsx", tmp_path / "out.xlsx", "incidents", "REPORT_NUMBER", "NARRATIVE",
                          spans) == 2
    assert changed_cells(tmp_path / "in.xlsx", tmp_path / "out.xlsx", "incidents") == {"B2", "B3"}
    sheet = openpyxl.load_workbook(tmp_path / "out.xlsx")["incidents"]
    assert (sheet["B2"].value, sheet["B3"].value, sheet["C3"].value) == ("CALLED [NAME]", "MET [NAME]", "MET MS. DIAZ")
    with zipfile.ZipFile(tmp_path / "in.xlsx") as before, zipfile.ZipFile(tmp_path / "out.xlsx") as after:
        assert after.namelist() == before.namelist()
        assert [name for name in before.namelist() if before.read(name) != after.read(name)] == [
            "xl/worksheets/sheet1.xml", "xl/sharedStrings.xml"]


def test_contact_details_are_removed_without_review():
    text = ("CALL (713) 555-0100, 713-555-0100, 713.555.0100 OR 713 555 0100; WRITE J.DOE@EXAMPLE.COM. REPORT "
            "20200001 (SEE 20180234-30115) ON 10-28-2026 AND 2026-10-28, DOCKET PHMSA-2016-0136, CPF 3-2021-5001")
    assert scrub_text(text, []) == (
        "CALL [phone removed], [phone removed], [phone removed] OR [phone removed]; WRITE [email removed]. REPORT "
        "20200001 (SEE 20180234-30115) ON 10-28-2026 AND 2026-10-28, DOCKET PHMSA-2016-0136, CPF 3-2021-5001")


def test_an_honorific_in_any_case_before_title_case_names():
    letter = ("Dear Ms. Jane Roe:\ncc: Mr. John Q. Public, Vice President\n"
              "Mr. Sam Sample \nPresident\nmr. doe wrote that the valve closed in 10 ms. The line")
    assert [hit.match for hit in find_names([("raw/o/1.txt", "1", letter)])] == [
        "Ms. Jane Roe", "Mr. John Q. Public", "Mr. Sam Sample", "ms. The"]  # a name on one line, initials too


def test_the_release_check_names_contact_details_and_names_not_kept():
    records = [("raw/x.xlsx", "20200001", "CALLED [NAME] AT 713-555-0100 NEAR 12 OAK DR AND MS JONES"),
               ("raw/o/1.txt", "1", "Dear Mr. Roe: please write to j.doe@example.com")]
    keeps = {("raw/x.xlsx", "20200001", "DR AND")}
    with pytest.raises(ScrubIncomplete) as failure:
        check_privacy(records, keeps)
    assert failure.value.problems == [
        "raw/x.xlsx 20200001: a phone number", "raw/x.xlsx 20200001: 'MS JONES' is not a reviewed keep",
        "raw/o/1.txt 1: an e-mail address", "raw/o/1.txt 1: 'Mr. Roe' is not a reviewed keep"]
    check_privacy([("raw/x.xlsx", "20200001", "CALLED [NAME] NEAR 12 OAK DR AND [NAME]")], keeps)  # passes
