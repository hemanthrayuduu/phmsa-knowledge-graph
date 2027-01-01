import csv
import zipfile
from pathlib import Path

import openpyxl
import pytest

from phmsa_kg.snapshot.scrub import (
    NARRATIVES,
    ORDERS,
    PHONE,
    REVIEW_COLUMNS,
    ScrubIncomplete,
    apply_review,
    changed_cells,
    check_privacy,
    find_names,
    other_mentions,
    read_keeps,
    read_review,
    read_scrubs,
    scrub_text,
    scrub_workbook,
    staged_texts,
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


@pytest.mark.parametrize("spans, narratives", [
    ({"20200001": ["MS. DIAZ"], "20200002": ["MS. DIAZ"]},  # both become the same text: the string is rewritten
     ("MET [NAME] AND DR SMITH", "MET [NAME] AND DR SMITH")),
    ({"20200001": ["MS. DIAZ"], "20200002": ["MS. DIAZ", "DR SMITH"]},  # two texts: each gets a new string
     ("MET [NAME] AND DR SMITH", "MET [NAME] AND [NAME]"))])
def test_shared_string_used_by_two_narratives_leaves_no_remnant(tmp_path, spans, narratives):
    shared_string_workbook(tmp_path / "in.xlsx", [
        ["REPORT_NUMBER", "NARRATIVE", "OTHER"],
        ["20200001", "MET MS. DIAZ AND DR SMITH", "SAME"],  # one shared string for both narratives, and no other cell
        ["20200002", "MET MS. DIAZ AND DR SMITH", "SAME"]])
    assert scrub_workbook(tmp_path / "in.xlsx", tmp_path / "out.xlsx", "incidents", "REPORT_NUMBER", "NARRATIVE",
                          spans) == 2
    assert changed_cells(tmp_path / "in.xlsx", tmp_path / "out.xlsx", "incidents") == {"B2", "B3"}
    sheet = openpyxl.load_workbook(tmp_path / "out.xlsx")["incidents"]
    assert (sheet["B2"].value, sheet["B3"].value) == narratives
    with zipfile.ZipFile(tmp_path / "out.xlsx") as after:
        assert "DIAZ" not in after.read("xl/sharedStrings.xml").decode()  # no string, used or not, keeps the name


def test_contact_details_are_removed_without_review():
    text = ("CALL (713) 555-0100, 713-555-0100, 713.555.0100 OR 713 555 0100; WRITE J.DOE@EXAMPLE.COM. REPORT "
            "20200001 (SEE 20180234-30115) ON 10-28-2026 AND 2026-10-28, DOCKET PHMSA-2016-0136, CPF 3-2021-5001")
    assert scrub_text(text, []) == (
        "CALL [phone removed], [phone removed], [phone removed] OR [phone removed]; WRITE [email removed]. REPORT "
        "20200001 (SEE 20180234-30115) ON 10-28-2026 AND 2026-10-28, DOCKET PHMSA-2016-0136, CPF 3-2021-5001")


def test_email_containing_a_name_is_removed():
    assert scrub_text("write Jane.Roe@example.com, Ms. Roe", ["Ms. Roe", "Roe"]) == "write [email removed], [NAME]"


def test_an_honorific_in_any_case_before_title_case_names():
    letter = ("Dear Ms. Jane Roe:\ncc: Mr. John Q. Public, Vice President\n"
              "Mr. Sam Sample \nPresident\nmr. doe wrote that the valve closed in 10 ms. The line")
    assert [hit.match for hit in find_names([("raw/o/1.txt", "1", letter)])] == [
        "Ms. Jane Roe", "Mr. John Q. Public", "Mr. Sam Sample", "ms. The"]  # a name on one line, initials too


@pytest.mark.parametrize("text, found", [
    ("Dear Mr. O'Brien:", ["Mr. O'Brien"]),  # an apostrophe after the first capital
    ("Dear Mr. O’Brien and MR. O’NEILL:", ["Mr. O’Brien", "MR. O’NEILL"]),  # the typographic one, as orders write it
    ("Dear Ms. Élise Roe:", ["Ms. Élise Roe"]),  # a Latin capital
    ("CALLED MR.SMITH AT HOME", ["MR.SMITH"]),  # no space after the dot
    ("12 OAK DR MR JONES SAID", ["MR JONES"]),  # an honorific is never the name, so DR MR can't hide MR JONES
    # what today's shapes match stays, so reviewed keeps line up, and the longer name an added shape finds comes too
    ("Dear Ms. Jane O'Brien:", ["Ms. Jane", "Ms. Jane O'Brien"]),
    ("Dear Ms. Jane Élise Roe:", ["Ms. Jane", "Ms. Jane Élise Roe"]),
    ("Dear Mr. Muñoz:", ["Mr. Mu", "Mr. Muñoz"]),  # the name goes on past "Mr. Mu", which alone is no whole word
    ("MR.SMITH-DR JONES", ["MR.SMITH-DR", "DR JONES"]),  # candidates may overlap: a new shape can't hide an old one
])
def test_finder_shapes(text, found):
    assert [hit.match for hit in find_names([("raw/o/1.txt", "1", text)])] == found


@pytest.mark.parametrize("text, scrubbed", [
    ("MR.SMITH-DR JONES SAID", "[NAME] SAID"),  # two candidates share DR: replacing one would break up the other
    ("Dear Mr. Quarvel-Dr. Jones, thank you", "Dear [NAME], thank you"),
    ("MR SMITH-DR JONES SAID", "[NAME] SAID"),  # the same with the earlier shapes alone
    ("Dear Ms. Jane O'Brien, thank you", "Dear [NAME], thank you"),  # one candidate inside another
    ("Dear Ms. Jane Élise Roe, thank you", "Dear [NAME], thank you"),
    ("Dear Mr. Muñoz, thank you", "Dear [NAME], thank you"),
])
def test_scrubbing_every_candidate_leaves_no_name_word_for_the_gate_to_miss(text, scrubbed):
    spans = [hit.match for hit in find_names([("raw/o/1.txt", "1", text)])]
    assert scrub_text(text, spans) == scrub_text(text, spans[::-1]) == scrubbed  # whichever span comes first
    check_privacy([("raw/o/1.txt", "1", scrubbed)], set(), {})  # and nothing is left for the gate to find


def test_the_release_check_names_contact_details_and_names_not_kept():
    records = [("raw/x.xlsx", "20200001", "CALLED [NAME] AT 713-555-0100 NEAR 12 OAK DR AND MS JONES"),
               ("raw/o/1.txt", "1", "Dear Mr. Roe: please write to j.doe@example.com")]
    keeps = {("raw/x.xlsx", "20200001", "DR AND")}
    with pytest.raises(ScrubIncomplete) as failure:
        check_privacy(records, keeps, {})
    assert failure.value.problems == [
        "raw/x.xlsx 20200001: a phone number", "raw/x.xlsx 20200001: 'MS JONES' is not a reviewed keep",
        "raw/o/1.txt 1: an e-mail address", "raw/o/1.txt 1: 'Mr. Roe' is not a reviewed keep"]
    check_privacy([("raw/x.xlsx", "20200001", "CALLED [NAME] NEAR 12 OAK DR AND [NAME]")], keeps, {})  # passes


def test_gate_refuses_an_unapplied_scrub_row(tmp_path):
    review = tmp_path / "name-review.csv"
    with review.open("w", newline="", encoding="utf-8-sig") as handle:  # as a spreadsheet saves it, marked UTF-8
        csv.writer(handle).writerows([
            REVIEW_COLUMNS,
            ["raw/x.xlsx", "20200001", "MR. DOE", "", " MR. DOE ", "scrub"],  # row 2: applied
            ["raw/x.xlsx", "20200002", "MS. ROE", "", "ROE", "scrub"],  # row 3: its span is still in the record
            ["raw/x.xlsx", "20209999", "DR SMITH", "", "DR SMITH", "scrub"],  # row 4: no record has its key
            ["raw/x.xlsx", "20200002", "DR AND", "", "DR AND", "keep"]])
    assert read_review(review)["raw/x.xlsx", "20200001"] == ["MR. DOE"]  # without the spaces around it
    records = [("raw/x.xlsx", "20200001", "CALLED [NAME]"), ("raw/x.xlsx", "20200002", "ROE SAID OAK DR AND ELM")]
    with pytest.raises(ScrubIncomplete) as failure:
        check_privacy(records, read_keeps(review), read_scrubs(review))
    assert failure.value.problems == [  # each names the review row, never the span
        "review row 3: its span is still in raw/x.xlsx 20200002",
        "review row 4: raw/x.xlsx 20209999 matches no staged record"]


REVIEWED = {("raw/o/1.txt", "1"): ["Ms. Jane Doe", "Mr. Roe"]}  # a full name, and a surname on its own


@pytest.mark.parametrize("text, found", [
    ("PER JANE DOE, THE PUMP WAS RESET", ["JANE DOE"]),  # no title, and in capitals
    ("Jane Q. Doe called. Later Doe left.", ["Doe", "Jane Q. Doe"]),  # a middle initial, then the surname alone
    ("JANE\nDOE ARRIVED", ["JANE\nDOE"]),
    ("DOE CREEK AND MR. ROE", []),  # a surname alone may be a place or another person: the review decides those
    ("JANE DOERING", []),
    ("JANE DOE (DOE COUNTY SHERIFF) CALLED", ["JANE DOE"]),  # the surname is a place's or a company's name here too
    ("JANE DOE OF DOE CONSTRUCTION. DOE LEFT", ["JANE DOE"]),
])
def test_a_reviewed_full_name_is_found_in_every_record(text, found):
    records = [("raw/x.xlsx", "20200001", text)]
    assert other_mentions(records, REVIEWED) == ({("raw/x.xlsx", "20200001"): found} if found else {})


def test_a_name_reviewed_in_one_record_is_scrubbed_from_every_record(tmp_path):
    from conftest import write_incident_sheet

    for path, sheet in NARRATIVES.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        text = "PER JANE DOE THE PUMP WAS RESET" if sheet.startswith("hl") else "NEAR DOE CREEK"
        write_incident_sheet(target.parent, sheet, [{"REPORT_NUMBER": "20200001", "NARRATIVE": text}])
    orders = tmp_path / ORDERS
    orders.mkdir(parents=True)
    (orders / "1.txt").write_text("Dear Ms. Jane Doe:")
    review = {(f"{ORDERS}/1.txt", "1"): ["Ms. Jane Doe"]}
    scrubs = {2: (f"{ORDERS}/1.txt", "1", "Ms. Jane Doe")}
    with pytest.raises(ScrubIncomplete) as failure:  # the release gate finds it too, and doesn't print it
        check_privacy([("raw/x.xlsx", "20200001", "PER JANE DOE"), (f"{ORDERS}/1.txt", "1", "[NAME]")], set(), scrubs)
    assert failure.value.problems == ["raw/x.xlsx 20200001: a name that review row 2 removes elsewhere"]
    assert list(apply_review(tmp_path, review).values()) == [1, 0, 1]
    assert [text for _, _, text in staged_texts(tmp_path)] == [
        "PER [NAME] THE PUMP WAS RESET", "NEAR DOE CREEK", "Dear [NAME]:"]


@pytest.mark.parametrize("number", ["713-555-0100 x123", "(713) 555-0100 ext. 45", "713.555.0100 Ext 4567",
                                    "713 555 0100 extension 12", "713-555-\n0100", "(713)\n555-0100", "713 555\n0100",
                                    "713-555-0100"])
def test_phone_shapes(number):
    assert PHONE.fullmatch(number)
    assert scrub_text(f"CALL {number} TODAY", []) == "CALL [phone removed] TODAY"


@pytest.mark.parametrize("text", ["REPORT 20200001", "CPF 3-2021-5001", "ON 10-28-2026", "SEE 20180234-30115",
                                  "DOCKET PHMSA-2016-0136", "713-555-0100 EXT AND X", "BOX 123 456 78"])
def test_numbers_that_are_not_phones_are_left_alone(text):
    assert scrub_text(text, []) == text.replace("713-555-0100", "[phone removed]")


def test_check_privacy_prints_counts_only(tmp_path, monkeypatch, capsys):
    from conftest import write_incident_sheet

    from phmsa_kg import config
    from phmsa_kg.cli import main

    secrets = ["someone@example.com", "(713) 555-0100", "Ms. Zzyzx Quuxley"]
    narrative = f"WRITE {secrets[0]} OR CALL {secrets[1]}, ASK {secrets[2]}. ALSO {secrets[0]}"
    for path, sheet in NARRATIVES.items():
        target = tmp_path / "raw" / Path(path).relative_to("raw")
        target.parent.mkdir(parents=True, exist_ok=True)
        rows = [{"REPORT_NUMBER": "1", "NARRATIVE": narrative if sheet.startswith("hl") else "NOTHING HERE"}]
        write_incident_sheet(target.parent, sheet, rows)
    order = tmp_path / ORDERS.replace("raw/", "raw/", 1)
    order.mkdir(parents=True)
    (order / "3-2021-5001.txt").write_text("NO CONTACT DETAILS")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "PRIVATE_DIR", tmp_path / "private")  # no review list: every candidate is unreviewed
    assert main(["snapshot", "check-privacy"]) == 1  # something was found
    shown = capsys.readouterr()
    assert shown.out.splitlines()[-3:] == ["e-mail addresses: 2", "phone numbers: 1", "name candidates not reviewed: 1"]
    assert not any(secret in shown.out + shown.err or secret.split()[-1] in shown.out + shown.err for secret in secrets)
