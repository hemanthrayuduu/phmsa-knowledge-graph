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
