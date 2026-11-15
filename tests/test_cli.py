from pathlib import Path
from types import SimpleNamespace

import neo4j
import pytest

from phmsa_kg import build as build_module
from phmsa_kg import cli, config
from phmsa_kg.build import BuildResult
from phmsa_kg.cli import holds_latest_build, main
from phmsa_kg.facts.models import FactSet
from phmsa_kg.ingest.incidents import ContactDetailsPresent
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


def test_cli_reports_contact_details(monkeypatch, capsys):
    def refuse(**kwargs):  # a reader found a value in a people column, so nothing is built
        raise ContactDetailsPresent(["annual_hazardous_liquid_2020.xlsx PARTNPREPEMAIL"])

    monkeypatch.setattr(cli, "build_slice", refuse)
    assert main(["build", "--all", "--no-neo4j"]) == 1
    assert "contact details found in annual_hazardous_liquid_2020.xlsx PARTNPREPEMAIL" in capsys.readouterr().err


class MarkedDriver:
    """A driver whose database holds a build marker with the given id (or none) and answers nothing else."""

    def __init__(self, build_id: str | None):
        self.build_id = build_id
        self.asked: list[tuple[str, dict]] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def session(self, **settings):
        return self

    def run(self, query, **parameters):
        self.asked.append((query, parameters))
        rows = [] if self.build_id is None else [{"id": self.build_id}]
        return SimpleNamespace(data=lambda: rows)


@pytest.fixture
def latest_build(tmp_path, monkeypatch):
    """A build directory whose latest build is `build-2`, with empty facts."""
    (tmp_path / "build-2").mkdir()
    (tmp_path / "build-2" / "facts.json").write_text(FactSet().model_dump_json())
    (tmp_path / "latest.txt").write_text("build-2\n")
    monkeypatch.setattr(config, "BUILD_DIR", tmp_path)
    return "build-2"


def test_the_guard_accepts_a_database_loaded_from_the_latest_build(latest_build, capsys):
    driver = MarkedDriver(latest_build)

    assert holds_latest_build(driver) is True

    assert capsys.readouterr().err == ""
    query, parameters = driver.asked[0]
    assert "Build {project: $project}" in query and parameters == {"project": "phmsa-kg"}


@pytest.mark.parametrize("held", [None, "build-1"])
def test_the_guard_refuses_a_missing_or_different_build_marker(latest_build, capsys, held):
    assert holds_latest_build(MarkedDriver(held)) is False
    assert capsys.readouterr().err.strip() == (
        "Neo4j doesn't hold the latest build (the Neo4j tests replace it): run make demo-db")


def test_the_guard_explains_a_missing_build(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "BUILD_DIR", tmp_path)  # nothing built yet
    assert holds_latest_build(MarkedDriver("build-2")) is False
    assert "run make build first" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["ask", "cq4", "--system", "hl"], ["communities", "--system", "gt"],
                                  ["communities", "--system", "hl", "--save"], ["central-rules"],
                                  ["lookalikes", "--operator", "11169"], ["lookalikes", "--penalized"],
                                  ["lookalikes", "--save"]])
def test_analytics_commands_refuse_a_database_that_is_not_the_latest_build(latest_build, monkeypatch, capsys, argv):
    driver = MarkedDriver("test-fixture")  # what the Neo4j tests leave behind
    monkeypatch.setattr(neo4j.GraphDatabase, "driver", lambda *args, **kwargs: driver)

    assert main(argv) == 1

    assert "Neo4j doesn't hold the latest build (the Neo4j tests replace it): run make demo-db" in (
        capsys.readouterr().err)
    assert len(driver.asked) == 1  # only the marker was read: nothing was answered, nothing saved


def test_ask_cq4_notes_what_the_installation_year_describes(latest_build, monkeypatch, capsys):
    monkeypatch.setattr(neo4j.GraphDatabase, "driver", lambda *args, **kwargs: MarkedDriver(latest_build))
    monkeypatch.setattr(cli, "ask_neo4j_cq4", lambda driver, system, state: [
        {"decade": "2010s", "incidents": 3, "mile_years": 1000.0, "rate": 3.0}])

    assert main(["ask", "cq4", "--system", "hl"]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == ("Note: the year is when the item involved was installed, often a valve, fitting or other "
                         "equipment and not the pipe, so read newer decades with care")
    assert "0 of 0 line-pipe incidents have an installation year" in lines[-2]


@pytest.mark.parametrize("argv", [["central-rules", "-k", "0"], ["central-rules", "-k", "-1"],
                                  ["lookalikes", "--save", "-k", "0"], ["lookalikes", "--operator", "1", "-k", "-1"],
                                  ["lookalikes", "--penalized", "-k", "two"]])
def test_k_must_be_a_positive_whole_number(monkeypatch, capsys, argv):
    def no_database(*args, **kwargs):
        raise AssertionError("the arguments are refused before Neo4j is opened")

    monkeypatch.setattr(neo4j.GraphDatabase, "driver", no_database)
    with pytest.raises(SystemExit) as stop:
        main(argv)
    assert stop.value.code == 2 and "positive whole number" in capsys.readouterr().err


def test_k_accepts_a_positive_whole_number(latest_build, monkeypatch, capsys):
    monkeypatch.setattr(neo4j.GraphDatabase, "driver", lambda *args, **kwargs: MarkedDriver(latest_build))
    asked = []
    monkeypatch.setattr(cli, "central_rules", lambda driver, part, k: asked.append(k) or {"rules": [], "left_out": []})

    assert main(["central-rules", "-k", "3"]) == 0 and asked == [3]


def test_central_rules_takes_any_of_the_three_parts(latest_build, monkeypatch, capsys):
    monkeypatch.setattr(neo4j.GraphDatabase, "driver", lambda *args, **kwargs: MarkedDriver(latest_build))
    asked = []
    monkeypatch.setattr(cli, "central_rules",
                        lambda driver, part, k: asked.append(part) or {"rules": [], "left_out": []})

    for part in (191, 192, 195):
        assert main(["central-rules", "--part", str(part)]) == 0
        assert f", in Part {part}" in capsys.readouterr().out
    assert asked == [191, 192, 195]
    with pytest.raises(SystemExit) as stop:
        main(["central-rules", "--part", "193"])  # a part the graph doesn't hold
    assert stop.value.code == 2


def test_ask_cq4_by_material_gives_the_groups_and_the_caveat(latest_build, monkeypatch, capsys):
    monkeypatch.setattr(neo4j.GraphDatabase, "driver", lambda *args, **kwargs: MarkedDriver(latest_build))
    monkeypatch.setattr(cli, "ask_neo4j_cq4_material", lambda driver, system: [
        {"material": "steel", "incidents": 3, "mile_years": 1000.0, "rate": 3.0},
        {"material": "unknown", "incidents": 2, "mile_years": 0.0, "rate": None}])

    assert main(["ask", "cq4", "--system", "gt", "--by", "material"]) == 0

    out = capsys.readouterr().out
    assert "material of the item involved" in out and "steel" in out and "n/a" in out
    assert out.splitlines()[-1].startswith("Note: the material is that of the item involved")
    with pytest.raises(SystemExit):  # the material miles have no state
        main(["ask", "cq4", "--system", "gt", "--by", "material", "--state", "TX"])


def test_ask_cq4_hl_plastic_has_no_rate(latest_build, monkeypatch, capsys):
    monkeypatch.setattr(neo4j.GraphDatabase, "driver", lambda *args, **kwargs: MarkedDriver(latest_build))
    monkeypatch.setattr(cli, "ask_neo4j_cq4_material", lambda driver, system: [
        {"material": "steel", "incidents": 3, "mile_years": 1000.0, "rate": 3.0},
        {"material": "plastic", "incidents": 0, "mile_years": 50.0, "rate": 0.0}])

    assert main(["ask", "cq4", "--system", "hl", "--by", "material"]) == 0

    out = capsys.readouterr().out
    assert "0.000" not in out and "no plastic value" in out
    assert out.splitlines()[-1].startswith("Note: the material is that of the item involved")


def test_links_accept_takes_only_a_full_build(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "BUILD_DIR", tmp_path)
    monkeypatch.setattr(config, "LINK_BASELINES", tmp_path / "link-baselines.json")
    (tmp_path / "slice-20260101T000000Z").mkdir()
    (tmp_path / "slice-20260101T000000Z" / "links.json").write_text("{}")
    (tmp_path / "latest.txt").write_text("slice-20260101T000000Z")  # the last build was the slice
    assert main(["links", "accept", "--note", "first"]) == 1
    assert "full build" in capsys.readouterr().err and not (tmp_path / "link-baselines.json").exists()


def test_backtest_writes_the_report_only_when_asked(tmp_path, monkeypatch, capsys):
    report = tmp_path / "test-1-backtest.md"
    report.write_text("the committed report")
    monkeypatch.setattr(cli, "load_facts", lambda: FactSet())
    monkeypatch.setattr(cli, "run_backtest", lambda facts: {"build_id": "all-x"})
    monkeypatch.setattr(cli, "render_report", lambda result: "a new report")
    monkeypatch.setattr(cli, "latest_dir", lambda: tmp_path)
    monkeypatch.setattr(cli, "REPORT_FILE", report)
    assert main(["backtest"]) == 0
    assert report.read_text() == "the committed report" and (tmp_path / cli.BACKTEST_FILE).exists()
    assert main(["backtest", "--report"]) == 0
    assert report.read_text() == "a new report"
