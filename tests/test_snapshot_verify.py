import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timedelta

import pytest

from phmsa_kg import build as build_module
from phmsa_kg import config
from phmsa_kg.build import build_slice
from phmsa_kg.snapshot.verify import SnapshotMismatch, code_commit, load_snapshot, verify_snapshot


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def write_snapshot(root, sources, sums):
    """`snapshot.json` for tag `t` with these sources (name -> paths), and a SHA256SUMS with this text."""
    (root / "SHA256SUMS").write_text(sums)
    (root / "snapshot.json").write_text(json.dumps({"tag": "t", "sources": {
        name: {"as_of": "2026-01-01", "paths": paths} for name, paths in sources.items()}}))


def test_verify_names_each_problem(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "a.txt").write_text("a")
    (raw / "b.txt").write_text("changed")
    (tmp_path / "SHA256SUMS").write_text(f"{sha('a')}  raw/a.txt\n{sha('b')}  raw/b.txt\n{sha('c')}  raw/c.txt\n")
    (tmp_path / "snapshot.json").write_text(json.dumps({"tag": "t", "sources": {
        "one": {"as_of": "2026-01-01", "paths": ["raw/a.txt"]},
        "two": {"as_of": "2026-01-01", "paths": ["raw/b.txt", "raw/c.txt"]},
        "three": {"as_of": "2026-01-01", "paths": ["raw/d/"]}}}))
    assert verify_snapshot(tmp_path, ["one"]).tag == "t"
    with pytest.raises(SnapshotMismatch) as failure:
        verify_snapshot(tmp_path, ["one", "two", "three"])
    assert failure.value.problems == ["raw/b.txt: checksum differs", "raw/c.txt: missing", "three: no files listed"]
    assert all(problem in str(failure.value) for problem in failure.value.problems)


def test_problems_follow_the_checksum_file_and_then_the_given_sources(tmp_path):
    (tmp_path / "raw").mkdir()
    for name in ("z", "a"):
        (tmp_path / "raw" / f"{name}.txt").write_text("changed")
    write_snapshot(tmp_path, {"s1": ["raw/a.txt"], "s2": ["raw/z.txt"], "s3": ["raw/none/"], "s4": ["raw/nothing/"]},
                   f"{sha('z')}  raw/z.txt\n{sha('a')}  raw/a.txt\n")  # neither alphabetical order nor source order
    with pytest.raises(SnapshotMismatch) as failure:
        verify_snapshot(tmp_path, ["s4", "s1", "s3", "s2"])
    assert failure.value.problems == ["raw/z.txt: checksum differs", "raw/a.txt: checksum differs",
                                      "s4: no files listed", "s3: no files listed"]


def test_a_path_covers_only_that_file_or_that_folder(tmp_path):
    (tmp_path / "raw" / "d").mkdir(parents=True)
    for name in ("raw/a.txt", "raw/d/x.txt"):
        (tmp_path / name).write_text("ok")
    for name in ("raw/a.txt.bak", "raw/dd.txt"):  # listed with other checksums, but inside neither source
        (tmp_path / name).write_text("stale")
    sums = "".join(f"{sha(text)}  {name}\n" for name, text in
                   {"raw/a.txt": "ok", "raw/a.txt.bak": "fresh", "raw/d/x.txt": "ok", "raw/dd.txt": "fresh"}.items())
    write_snapshot(tmp_path, {"file": ["raw/a.txt"], "folder": ["raw/d/"]}, sums)
    assert verify_snapshot(tmp_path, ["file", "folder"]).tag == "t"


def test_verify_names_a_source_the_snapshot_lacks(tmp_path):
    write_snapshot(tmp_path, {"one": ["raw/a.txt"]}, "")
    with pytest.raises(SnapshotMismatch) as failure:
        verify_snapshot(tmp_path, ["one", "two"])
    assert failure.value.problems == ["one: no files listed", "two: not in snapshot.json"]


def test_verify_rejects_a_line_that_is_not_a_checksum(tmp_path):
    write_snapshot(tmp_path, {"one": ["raw/a.txt"]}, f"{sha('a')}  raw/a.txt\n<<<<<<< HEAD\n")  # a merge conflict
    with pytest.raises(SnapshotMismatch) as failure:
        verify_snapshot(tmp_path, ["one"])
    assert failure.value.problems == ["SHA256SUMS line 2: not a checksum entry"]


def test_build_stops_before_reading_an_unverified_snapshot(tmp_path):
    shutil.copy(config.DATA_DIR / "snapshot.json", tmp_path)
    (tmp_path / "SHA256SUMS").write_text("")
    with pytest.raises(SnapshotMismatch):
        build_slice(data_dir=tmp_path, build_dir=tmp_path / "build", load_neo4j=False)
    assert not (tmp_path / "build").exists()


def test_build_json_records_the_snapshot_and_the_code(tmp_path, monkeypatch, tiny_facts):
    monkeypatch.setattr(build_module, "verify_snapshot", lambda data_dir, sources: load_snapshot())
    monkeypatch.setattr(build_module, "read_narratives", lambda *args: {})  # no raw file is read
    monkeypatch.setattr(build_module, "build_facts", lambda *args, **kwargs: tiny_facts)
    result = build_slice(build_dir=tmp_path, operators=iter([11169]), load_neo4j=False)  # even a one-shot iterable
    record = json.loads((result.out_dir / "build.json").read_text())
    assert list(record) == ["build_id", "snapshot", "code_commit", "started", "finished", "operators",
                          "embedding"]
    assert record["build_id"] == result.build_id and record["snapshot"] == load_snapshot().tag
    assert record["code_commit"] == code_commit() and record["operators"] == [11169]
    started, finished = datetime.fromisoformat(record["started"]), datetime.fromisoformat(record["finished"])
    assert started <= finished and started.utcoffset() == finished.utcoffset() == timedelta(0)


def test_code_commit_names_the_commit_and_marks_changes(tmp_path, monkeypatch):
    def git(*args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        done = subprocess.run(["git", *identity, *args], cwd=tmp_path, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))  # don't look for a repository above tmp_path
    assert code_commit() == "unknown"  # not a repository
    git("init")
    assert code_commit() == "unknown"  # no commit yet
    (tmp_path / "a.txt").write_text("a")
    git("add", "a.txt")
    git("commit", "-m", "first")
    commit = git("rev-parse", "HEAD")
    assert code_commit() == commit
    (tmp_path / "untracked.txt").write_text("not tracked")
    assert code_commit() == commit  # a file git doesn't track doesn't count
    (tmp_path / "a.txt").write_text("changed")
    assert code_commit() == commit + "-dirty"


@pytest.mark.data
def test_current_snapshot_verifies(raw_dir):
    assert verify_snapshot(config.DATA_DIR, config.BUILD_SOURCES).tag.startswith("data-")


def test_every_path_the_build_reads_is_verified():
    from phmsa_kg.snapshot.verify import source_of

    snapshot = load_snapshot()
    read = [path for path, _ in config.INCIDENT_FILES.values()]
    read += [config.ENFORCEMENT_FILE, config.ANNUAL_HL_DIR, config.ANNUAL_GT_DIR, config.ECFR_DIR, config.TOC_FILE,
             config.FINAL_ORDERS_DIR, config.FINAL_ORDERS_DIR / "manifest.csv",
             config.ECFR_VERSIONS_DIR / "part-195" / "2020-01-01.xml"]
    for part in ("191", "192", "195"):
        read += [config.part_xml(part), config.part_versions_file(part)]
    unverified = [path.relative_to(config.DATA_DIR).as_posix() for path in read
                  if source_of(path, snapshot) not in config.BUILD_SOURCES]
    assert unverified == []
    assert source_of(config.RAW_DIR / "not-listed.txt", snapshot) is None
