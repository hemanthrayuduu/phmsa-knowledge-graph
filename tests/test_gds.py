import pytest


@pytest.mark.neo4j
def test_gds_is_installed(neo4j_reader):
    with neo4j_reader.session() as session:
        assert session.run("RETURN gds.version() AS version").single()["version"].startswith("2.")
