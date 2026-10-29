from pathlib import Path

import pytest

from phmsa_kg import build as build_module
from phmsa_kg import cli, config
from phmsa_kg.build import BuildResult
from phmsa_kg.cli import main
from phmsa_kg.snapshot.verify import SnapshotMismatch


def test_cli_rejects_an_incident_id_without_its_system(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["ask", "cq2", "--incident", "20100181"])
    assert stop.value.code == 2 and "hl/20100181" in capsys.readouterr().err


def test_cli_explains_a_missing_build(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "BUILD_DIR", tmp_path)  # an empty build directory: nothing built yet
    assert main(["ask", "cq1"]) == 1
    assert "run make build first" in capsys.readouterr().err


def test_cli_explains_an_unreachable_neo4j(monkeypatch, capsys):
    monkeypatch.setattr(config, "NEO4J_URI", "bolt://127.0.0.1:1")  # nothing listens there
    assert main(["ask", "cq3", "--store", "neo4j"]) == 1
    assert "make up" in capsys.readouterr().err


def fake_build(message: str):
    def build(**kwargs):
        return BuildResult("all-test", Path("data/build/all-test"), {"incidents": 1}, message.startswith("loaded"),
                           message)

    return build


@pytest.mark.parametrize("command", ["build", "slice"])
@pytest.mark.parametrize("message", ["failed: Neo4j was cleared but the load didn't finish (boom); run the build again",
                                     "skipped: Neo4j isn't reachable (boom)"])
def test_a_requested_neo4j_load_that_did_not_happen_exits_non_zero(monkeypatch, capsys, command, message):
    monkeypatch.setattr(cli, "build_slice", fake_build(message))
    assert main([command]) == 1
    assert f"Neo4j: {message}" in capsys.readouterr().out  # the build is reported either way


def test_a_loaded_build_and_a_build_without_neo4j_exit_zero(monkeypatch):
    monkeypatch.setattr(cli, "build_slice", fake_build("loaded 1 nodes"))
    assert main(["build", "--all"]) == 0
    monkeypatch.setattr(cli, "build_slice", fake_build("skipped (--no-neo4j)"))
    assert main(["build", "--all", "--no-neo4j"]) == 0


def test_cli_names_each_snapshot_problem(monkeypatch, capsys):
    def refuse(data_dir, sources):
        raise SnapshotMismatch(["raw/b.txt: checksum differs", "raw/c.txt: missing"])

    monkeypatch.setattr(build_module, "verify_snapshot", refuse)  # the build stops here, before it reads anything
    assert main(["slice", "--no-neo4j"]) == 1
    err = capsys.readouterr().err
    assert "raw/b.txt: checksum differs" in err and "raw/c.txt: missing" in err
