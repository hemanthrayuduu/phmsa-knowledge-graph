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
    import yaml

    from phmsa_kg.load.neo4j_loader import ForeignDatabase, clear_database

    try:  # clears the project's own data only; refuses a database holding anything else
        clear_database(driver, yaml.safe_load(config.MAPPING_FILE.read_text()))
    except ForeignDatabase as exc:
        driver.close()
        pytest.skip(str(exc))
    yield driver
    driver.close()


@pytest.fixture
def tiny_facts():
    """Marshall (significant by cost and by volume) plus a small leak that isn't significant."""
    from datetime import date

    from phmsa_kg.facts.models import Cause, FactSet, Incident, Operator
    from phmsa_kg.ids import cause_iri, incident_iri, operator_iri

    category = cause_iri("MATERIAL FAILURE OF PIPE OR WELD")
    detail = cause_iri("MATERIAL FAILURE OF PIPE OR WELD", "ENVIRONMENTAL CRACKING-RELATED")

    def incident(report: str, day: date, state: str, cost: float, barrels: float, flag: bool) -> Incident:
        return Incident(iri=incident_iri("hl", report), system="hl", report_number=report,
                        operator_iri=operator_iri(11169), date=day, state=state, line_pipe=True, cause_iri=detail,
                        fatalities=0, injuries=0, cost_1984=cost, barrels=barrels, hvl=False, fire=False,
                        explosion=False, phmsa_significant_flag=flag)

    return FactSet(
        operators=[Operator(iri=operator_iri(11169), operator_id=11169, name="ENBRIDGE ENERGY, LIMITED PARTNERSHIP")],
        causes=[Cause(iri=category, label="MATERIAL FAILURE OF PIPE OR WELD"),
                Cause(iri=detail, label="ENVIRONMENTAL CRACKING-RELATED", broader_iri=category)],
        incidents=[incident("20100181", date(2010, 7, 25), "MI", 459905574.85, 20082.0, True),
                   incident("20990001", date(2020, 1, 1), "TX", 1000.0, 1.0, False)],
    )
