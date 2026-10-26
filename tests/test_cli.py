import pytest

from phmsa_kg import config
from phmsa_kg.cli import main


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
