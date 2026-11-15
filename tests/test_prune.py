import json

import pytest

from phmsa_kg import config
from phmsa_kg.cli import main
from phmsa_kg.prune import prune


def make_build(root, name, finished=True):
    (root / name).mkdir()
    (root / name / "facts.json").write_text("x" * 1000)
    if finished:
        (root / name / "build.json").write_text("{}")


def test_prune_keeps_latest_and_pinned_builds(tmp_path, monkeypatch, capsys):
    builds = tmp_path / "build"
    builds.mkdir()
    for name in ("all-20261029T103954Z", "all-20261101T000000Z", "all-20261102T000000Z", "all-20261103T000000Z",
                 "slice-20261104T000000Z", "all-20261105T000000Z"):
        make_build(builds, name)
    make_build(builds, "all-20261106T000000Z", finished=False)  # a failed build: no build.json
    (builds / "elsewhere").mkdir()  # not a build: never touched
    (builds / "latest.txt").write_text("all-20261105T000000Z")
    (builds / "keep.txt").write_text("# the full build the first results came from\nall-20261029T103954Z\n")
    gold = tmp_path / "gold.json"
    gold.write_text(json.dumps({"build": "all-20261102T000000Z", "questions": []}))
    freed = prune(builds, gold)
    assert sorted(p.name for p in builds.iterdir()) == [
        "all-20261029T103954Z", "all-20261102T000000Z", "all-20261105T000000Z", "elsewhere", "keep.txt", "latest.txt"]
    assert sorted(freed) == ["all-20261101T000000Z", "all-20261103T000000Z", "all-20261106T000000Z",
                             "slice-20261104T000000Z"]
    assert all(size >= 1000 for size in freed.values())
    monkeypatch.setattr(config, "BUILD_DIR", builds)
    assert main(["prune"]) == 0
    assert "Kept 2 builds, removed 1" in capsys.readouterr().out


def test_prune_refuses_without_a_latest_build(tmp_path):
    import pytest

    make_build(tmp_path, "all-20261101T000000Z")
    with pytest.raises(FileNotFoundError):
        prune(tmp_path, tmp_path / "gold.json")
    assert (tmp_path / "all-20261101T000000Z").exists()


def test_keep_txt_takes_a_path_and_refuses_a_line_that_names_no_build(tmp_path):
    builds = tmp_path / "build"
    for name in ("all-20260101T000000Z", "all-20260102T000000Z", "all-20260103T000000Z"):
        (builds / name).mkdir(parents=True)
        (builds / name / "build.json").write_text("{}")
    (builds / "latest.txt").write_text("all-20260103T000000Z")
    (builds / "keep.txt").write_text("data/build/all-20260101T000000Z\n")  # a path pins its build
    assert set(prune(builds, tmp_path / "gold.json")) == {"all-20260102T000000Z"}
    (builds / "keep.txt").write_text("all-20260101T000000Z\nthe oct build\n")
    with pytest.raises(ValueError, match="line 2"):
        prune(builds, tmp_path / "gold.json")
    assert (builds / "all-20260101T000000Z").exists()  # nothing deleted
