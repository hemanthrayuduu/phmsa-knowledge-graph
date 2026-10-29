import re
import tomllib

from phmsa_kg import config


def test_iri_base_and_slice():
    assert config.ONT == "https://hemanthrayuduu.github.io/phmsa-knowledge-graph/ontology#"
    assert config.ID == "https://hemanthrayuduu.github.io/phmsa-knowledge-graph/id/"
    assert config.SLICE_OPERATORS == (11169, 30829, 1845, 12470)


def test_neo4j_uri_is_fixed_to_the_local_database(monkeypatch):
    monkeypatch.setenv("NEO4J_URI", "bolt://some-other-project:7687")  # another tool's standard variable
    assert config.neo4j_settings()[0] == "bolt://localhost:7687"


def test_compose_publishes_ports_on_localhost_only():
    import yaml

    compose = yaml.safe_load((config.ROOT / "docker-compose.yml").read_text())
    ports = [p for service in compose["services"].values() for p in service.get("ports", [])]
    assert ports and all(str(p).startswith("127.0.0.1:") for p in ports)


def test_dotenv_reads_values_like_compose(tmp_path):
    (tmp_path / ".env").write_text(
        'A="se cret # kept"\nB=\'single\'\nC=plain  # a comment\nexport D=exported\n# E=off\n'
    )
    assert config._dotenv(tmp_path / ".env") == {"A": "se cret # kept", "B": "single", "C": "plain", "D": "exported"}


def test_dotenv_edge_cases(tmp_path):
    lines = [
        "F=pa#ss",  # a `#` with no space before it belongs to the value
        'G="quoted" # a comment after the closing quote',
        "H=a=b",  # only the first `=` splits
        "I=",
        "J= # a hash that starts the value is part of it",
        "  K  =  spaced  ",
        "L='it # stays'",
        'M="no closing quote',  # quotes that don't match are no quoting: read as an unquoted value
        "N=tab\t# only a space before the hash starts a comment",
    ]
    (tmp_path / ".env").write_text("\n".join(lines) + "\n")
    assert config._dotenv(tmp_path / ".env") == {
        "F": "pa#ss", "G": "quoted", "H": "a=b", "I": "", "J": "# a hash that starts the value is part of it",
        "K": "spaced", "L": "it # stays", "M": '"no closing quote',
        "N": "tab\t# only a space before the hash starts a comment",
    }
    assert config._dotenv(tmp_path / "missing.env") == {}


def test_lock_pins_every_dependency():
    project = tomllib.loads((config.ROOT / "pyproject.toml").read_text())["project"]
    extras = project["optional-dependencies"]
    wanted = project["dependencies"] + extras["dev"] + extras["snapshot"] + extras["agents"]
    name = lambda spec: re.split(r"[<>=\[ ;]", spec)[0].lower().replace("_", "-")
    locked = {name(line) for line in (config.ROOT / "requirements.lock").read_text().splitlines() if "==" in line}
    assert {name(spec) for spec in wanted} <= locked
