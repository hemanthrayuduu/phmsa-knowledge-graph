import pytest

from phmsa_kg import config


@pytest.fixture
def raw_dir():
    if not config.RAW_DIR.exists():
        pytest.skip("data/raw is not present (download the snapshot release)")
    return config.RAW_DIR


@pytest.fixture
def neo4j_driver():
    neo4j = pytest.importorskip("neo4j")
    uri, user, password = config.neo4j_settings()
    try:
        driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))
        driver.verify_connectivity()
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        pytest.skip(f"Neo4j is not reachable: {exc}")
    with driver.session() as session:  # only ever the local Docker database
        session.run("MATCH (n) DETACH DELETE n").consume()
    yield driver
    driver.close()
