from pathlib import Path

import pandas as pd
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
        return Incident(iri=incident_iri("hl", report), file="hl", system="hl", report_number=report,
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


def write_incident_sheet(directory: Path, sheet: str, rows: list[dict]) -> Path:
    """An incident workbook with one sheet. Every row must carry the same columns (use `hl_row` or `gas_row`)."""
    path = Path(directory) / f"{sheet}.xlsx"
    pd.DataFrame(rows, columns=list(rows[0])).to_excel(path, sheet_name=sheet, index=False)
    return path


def _incident_row(file: str, report: str, defaults: dict, cells: dict) -> dict:
    """Every column the reader needs plus the 12 contact columns, blank unless set."""
    from phmsa_kg.ingest.incidents import CONTACT_COLUMNS, incident_columns

    base = {column: "" for column in [*incident_columns(file), *CONTACT_COLUMNS]}
    return base | {
        "OPERATOR_ID": "1", "NAME": "A CO", "LOCAL_DATETIME": "2020-01-02 03:04:05", "ONSHORE_STATE_ABBREVIATION": "TX",
        "SYSTEM_PART_INVOLVED": "ONSHORE PIPELINE, INCLUDING VALVE SITES", "CAUSE": "CORROSION FAILURE",
        "CAUSE_DETAILS": "INTERNAL CORROSION", "FATAL": "0", "INJURE": "0", "IGNITE_IND": "NO", "EXPLODE_IND": "NO",
        "SIGNIFICANT": "NO", "ON_OFF_SHORE": "ONSHORE", "INSTALLATION_YEAR": "1990", "MATERIAL_INVOLVED": "CARBON STEEL",
    } | defaults | {"REPORT_NUMBER": report} | cells


def hl_row(report: str, **cells) -> dict:
    return _incident_row("hl", report, {"UNINTENTIONAL_RELEASE_BBLS": "10", "COMMODITY_RELEASED_TYPE": "CRUDE OIL"},
                         cells)


def gas_row(report: str, **cells) -> dict:
    return _incident_row("gt", report, {"SYSTEM_TYPE": "GT (Gas Transmission)", "PIPELINE_FUNCTION": "TRANSMISSION SYSTEM",
                                        "COMMODITY_RELEASED_TYPE": "NATURAL GAS"}, cells)


CASE_COLUMNS = ["CPF_Number", "Operator_ID", "Operator_Name", "Region", "Case_Type", "Cited_Regulations",
                "Violation_Category", "Proposed_Penalties", "Assessed_Penalties", "Case_Status", "Opened_Date",
                "Closed_Date", "Final_Order_Date", "Report_Number"]  # the enforcement columns the reader uses


def case_row(cpf: str, **cells) -> dict:
    """One enforcement case with every column the reader needs. Blank cells stay blank unless set."""
    return {column: "" for column in CASE_COLUMNS} | {
        "Operator_ID": "1", "Operator_Name": "A CO", "Case_Type": "Warning Letter", "Opened_Date": "1/2/20",
        "Violation_Category": "Reporting", "Cited_Regulations": "195.52(a)"} | {"CPF_Number": cpf} | cells


def write_cases(directory: Path, rows: list[dict]) -> Path:
    """A tab-separated enforcement export, as PHMSA writes it."""
    path = Path(directory) / "enforcement.txt"
    lines = ["\t".join(CASE_COLUMNS)] + ["\t".join(row[column] for column in CASE_COLUMNS) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="latin-1")
    return path
