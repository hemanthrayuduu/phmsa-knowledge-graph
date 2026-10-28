import pytest

from phmsa_kg import build as build_module
from phmsa_kg import config
from phmsa_kg.cli import main
from phmsa_kg.snapshot.verify import SnapshotMismatch


def test_cli_rejects_an_incident_id_without_its_system(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["ask", "cq2", "--incident", "20100181"])
    assert stop.value.code == 2 and "hl/20100181" in capsys.readouterr().err


def test_cli_explains_a_missing_build(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "BUILD_DIR", tmp_path)  # an empty build directory: nothing built yet
    assert main(["ask", "cq1"]) == 1
    assert "make slice" in capsys.readouterr().err


def test_cli_explains_an_unreachable_neo4j(monkeypatch, capsys):
    monkeypatch.setattr(config, "NEO4J_URI", "bolt://127.0.0.1:1")  # nothing listens there
    assert main(["ask", "cq3", "--store", "neo4j"]) == 1
    assert "make up" in capsys.readouterr().err


def test_cli_names_each_snapshot_problem(monkeypatch, capsys):
    def refuse(data_dir, sources):
        raise SnapshotMismatch(["raw/b.txt: checksum differs", "raw/c.txt: missing"])

    monkeypatch.setattr(build_module, "verify_snapshot", refuse)  # the build stops here, before it reads anything
    assert main(["slice", "--no-neo4j"]) == 1
    err = capsys.readouterr().err
    assert "raw/b.txt: checksum differs" in err and "raw/c.txt: missing" in err
