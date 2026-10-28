import hashlib
import json

import pytest

from phmsa_kg.snapshot.ecfr import ECFR_API, fetch_ecfr, section_dates
from phmsa_kg.snapshot.stage import stage


def test_section_dates_skip_appendices():
    versions = {"content_versions": [
        {"type": "section", "date": "2019-10-01"}, {"type": "appendix", "date": "2018-01-01"},
        {"type": "section", "date": "2016-12-19"}, {"type": "section", "date": "2019-10-01"}]}
    assert section_dates(versions) == ["2016-12-19", "2019-10-01"]


def test_fetch_ecfr_downloads_each_dated_part_once(tmp_path):
    asked = []

    def get(url):
        asked.append(url)
        return (json.dumps({"content_versions": [{"type": "section", "date": "2020-01-01"}]}).encode()
                if "/versions/" in url else b"<ECFR/>")

    current = tmp_path / "ecfr_title49_parts_192_195_2026-10-01"
    current.mkdir()
    for part in ("192", "195"):
        (current / f"versions-{part}.json").write_text(
            json.dumps({"content_versions": [{"type": "section", "date": "2021-02-02"}]}))
    assert fetch_ecfr(tmp_path, get=get) == {"191": 1, "192": 1, "195": 1}
    assert f"{ECFR_API}/full/2021-02-02/title-49.xml?part=195" in asked
    assert (tmp_path / "ecfr_title49_versions/part-191/2020-01-01.xml").read_bytes() == b"<ECFR/>"
    asked.clear()
    fetch_ecfr(tmp_path, get=get)
    assert asked == []


def test_a_date_before_the_first_issue_is_fetched_as_of_that_issue(tmp_path):
    asked = []
    earliest = json.dumps({"content_versions": [{"type": "section", "date": "2016-12-19"}]})

    def get(url):
        asked.append(url)
        return earliest.encode() if "/versions/" in url else b"<ECFR/>"

    current = tmp_path / "ecfr_title49_parts_192_195_2026-10-01"
    current.mkdir()
    for part in ("192", "195"):
        (current / f"versions-{part}.json").write_text(earliest)
    assert fetch_ecfr(tmp_path, get=get) == {"191": 1, "192": 1, "195": 1}  # still one date for each part
    assert not any("2016-12-19" in url for url in asked)  # the eCFR has nothing dated that early
    for part in ("191", "192", "195"):
        assert f"{ECFR_API}/full/2017-01-01/title-49.xml?part={part}" in asked
        assert (tmp_path / f"ecfr_title49_versions/part-{part}/2016-12-19.xml").read_bytes() == b"<ECFR/>"


def test_stage_copies_the_listed_files_and_will_not_run_over_a_staged_tag(tmp_path):
    data = tmp_path / "data"
    (data / "raw").mkdir(parents=True)
    (data / "raw" / "a.txt").write_text("a")
    (data / "raw" / "unlisted.txt").write_text("in data/raw, but not in SHA256SUMS")
    (data / "SHA256SUMS").write_text(f"{hashlib.sha256(b'a').hexdigest()}  raw/a.txt\n")
    (data / "snapshot.json").write_text(json.dumps({"tag": "t", "sources": {
        "s": {"as_of": "2026-01-01", "paths": ["raw/a.txt"]}}}))
    staged = stage("next", data_dir=data, staging=tmp_path / "staging")
    assert staged == tmp_path / "staging" / "next"
    assert [file.name for file in (staged / "raw").iterdir()] == ["a.txt"]
    (staged / "raw" / "a.txt").write_text("scrubbed")  # a later step changes a staged file
    with pytest.raises(FileExistsError) as failure:
        stage("next", data_dir=data, staging=tmp_path / "staging")
    assert str(staged) in str(failure.value)  # it names the folder to delete
    assert (staged / "raw" / "a.txt").read_text() == "scrubbed"
