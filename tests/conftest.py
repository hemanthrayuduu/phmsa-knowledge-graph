from pathlib import Path

import pandas as pd
import pytest

from phmsa_kg import config


@pytest.fixture(autouse=True)
def _no_graphdb_without_a_marker(request, monkeypatch, tmp_path_factory):
    """A test that isn't marked `graphdb` never reaches GraphDB, even once a license file exists: a build it runs
    finds no license and skips GraphDB."""
    if request.node.get_closest_marker("graphdb") is None:
        monkeypatch.setattr(config, "GRAPHDB_LICENSE", tmp_path_factory.getbasetemp() / "no-graphdb.license")


@pytest.fixture
def raw_dir():
    if not config.RAW_DIR.exists():
        pytest.skip("data/raw is not present (download the snapshot release)")
    return config.RAW_DIR


@pytest.fixture(scope="session")
def everything(tmp_path_factory):
    """The full build of every operator, run once per session for the tests that read its result."""
    from phmsa_kg.build import build_slice

    if not config.RAW_DIR.exists():
        pytest.skip("data/raw is not present (download the snapshot release)")
    return build_slice(build_dir=tmp_path_factory.mktemp("everything"), operators=None, load_neo4j=False)


@pytest.fixture
def neo4j_reader():
    """A driver for the local Neo4j that leaves the database as it is. Skips when Neo4j is down."""
    neo4j = pytest.importorskip("neo4j")
    uri, user, password = config.neo4j_settings()
    try:
        driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))
        driver.verify_connectivity()
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        pytest.skip(f"Neo4j is not reachable: {exc}")
    yield driver
    driver.close()


@pytest.fixture
def neo4j_driver(neo4j_reader, request):
    import yaml

    if request.node.get_closest_marker("neo4j") is None:  # make test-fast leaves out only the tests marked neo4j
        pytest.fail(f"{request.node.name} clears the database, so it must be marked @pytest.mark.neo4j")

    from phmsa_kg.load.neo4j_loader import ForeignDatabase, clear_database

    try:  # clears the project's own data only; refuses a database holding anything else
        clear_database(neo4j_reader, yaml.safe_load(config.MAPPING_FILE.read_text()))
    except ForeignDatabase as exc:
        pytest.skip(str(exc))
    return neo4j_reader


@pytest.fixture
def graphdb():
    """Sets GraphDB up and leaves it running. Skips without a license key, or when GraphDB isn't reachable."""
    from phmsa_kg.load.graphdb import graphdb_unavailable, setup_graphdb

    reason = graphdb_unavailable()
    if reason:
        pytest.skip(reason)
    setup_graphdb()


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


@pytest.fixture
def every_kind_of_fact(tiny_facts):
    """tiny_facts plus one fact of every other kind, with every optional field set, so the graph holds every kind of
    subject and every term `to_graph` writes: an operator alias, a manufacturer, a gas gathering incident, a Part 191
    section and a stub, a case with an alleged violation, a paragraph, a defined term and a section version, and
    decade and material mileage with every bucket."""
    from datetime import date

    from phmsa_kg.facts.models import (
        AllegedViolation,
        Case,
        Category,
        DecadeMileage,
        DefinedTerm,
        FinalOrder,
        Incident,
        Manufacturer,
        MaterialMileage,
        OrderOutcome,
        Paragraph,
        Section,
        SectionVersion,
    )
    from phmsa_kg.ids import (
        case_iri,
        category_iri,
        final_order_iri,
        incident_iri,
        manufacturer_iri,
        material_mileage_iri,
        mileage_iri,
        paragraph_iri,
        section_iri,
        term_iri,
        version_iri,
        violation_iri,
    )
    from phmsa_kg.ingest.mileage import BUCKET_NAMES, MATERIAL_NAMES

    facts = tiny_facts.model_copy(deep=True)
    (operator,) = facts.operators
    marshall = facts.incidents[0]
    operator.aliases = ["AN EARLIER NAME"]
    facts.manufacturers = [Manufacturer(iri=manufacturer_iri("A Pipe Maker"), name="A Pipe Maker",
                                        spellings=["A PIPE MAKER", "A PIPE MAKER INC"])]
    marshall.installation_year, marshall.material = 1968, "CARBON STEEL"
    marshall.mileage_unit_iri = mileage_iri("hl", 11169, 2010, "MI")
    marshall.manufacturer_iri = facts.manufacturers[0].iri
    facts.incidents.append(Incident(
        iri=incident_iri("gt", "20990010"), file="gt", system="gg", gathering_type="a", report_number="20990010",
        operator_iri=operator.iri, date=date(2021, 3, 1), state="TX", line_pipe=True, cause_iri=marshall.cause_iri,
        fatalities=0, injuries=0, cost_1984=10.0, barrels=None, hvl=False, fire=False, explosion=False,
        phmsa_significant_flag=False))
    corrosion_control = category_iri("Corrosion Control")
    facts.categories = [Category(iri=corrosion_control, label="Corrosion Control")]
    facts.sections = [
        Section(iri=section_iri("191.3"), number="191.3", part=191, title="Definitions."),
        Section(iri=section_iri("195.452"), number="195.452", part=195, title="Pipeline integrity management.",
                subpart="F", subpart_title="Operation and Maintenance", refers_to=["191.3"],
                amended=[date(2019, 10, 1)], paragraphs=[
                    Paragraph(iri=paragraph_iri("195.452", ["h"]), section_number="195.452", path=("h",), label="(h)",
                              text="(h) What actions must an operator take?"),
                    Paragraph(iri=paragraph_iri("195.452", ["h", "2"]), section_number="195.452", path=("h", "2"),
                              label="(2)", parent_iri=paragraph_iri("195.452", ["h"]), text="(2) Discovery.")]),
        Section(iri=section_iri("190.203"), number="190.203", part=190, title="Inspections.", stub=True)]
    cpf = "3-2020-5001"
    facts.cases = [Case(
        iri=case_iri(cpf), cpf=cpf, operator_iri=operator.iri, case_type="Notice of Probable Violation",
        opened=date(2020, 2, 3), region="Central", status="closed", closed=date(2021, 4, 5), proposed_penalty=1000.0,
        assessed_penalty=500.0, final_order=date(2021, 1, 2), names=[marshall.iri],
        violations=[AllegedViolation(iri=violation_iri(cpf, "195.452(h)(2)"), case_iri=case_iri(cpf),
                                     citation="195.452(h)(2)", section_number="195.452", paragraph="(h)(2)",
                                     category_iri=corrosion_control,
                                     paragraph_iri=paragraph_iri("195.452", ["h", "2"]), paragraph_exact=True,
                                     version_iri=version_iri("195.452", date(2019, 10, 1)), wording_may_differ=True)])]
    facts.terms = [DefinedTerm(iri=term_iri("191.3", "Gas"), label="Gas", section_number="191.3",
                               definition="means natural gas.", scope_kind="subpart", scope_part=191,
                               scope_subpart="A")]
    facts.versions = [SectionVersion(iri=version_iri("195.452", date(2019, 10, 1)), section_number="195.452",
                                     in_force_from=date(2019, 10, 1), in_force_until=date(2020, 7, 1),
                                     substantive=True, removed=False, text="§ 195.452 Pipeline integrity management.")]
    facts.mileage = [DecadeMileage(iri=marshall.mileage_unit_iri, system="hl", operator_iri=operator.iri, year=2010,
                                   state="MI", miles=12.0, onshore_miles=11.0,
                                   by_decade={decade: 1.0 for decade in BUCKET_NAMES})]
    facts.material_mileage = [MaterialMileage(iri=material_mileage_iri("hl", 11169, 2010), system="hl",
                                              operator_iri=operator.iri, year=2010, miles=12.0, onshore_miles=9.0,
                                              by_material={material: 1.0 for material in MATERIAL_NAMES})]
    facts.final_orders = [FinalOrder(iri=final_order_iri(cpf), case_iri=case_iri(cpf), cpf=cpf, doc_type="Final Order",
                                     date=date(2021, 1, 2), url="https://example.org/order.pdf", words=100)]
    facts.order_outcomes = [OrderOutcome(violation_iri=facts.cases[0].violations[0].iri,
                                         order_iri=final_order_iri(cpf), outcome="upheld", quote="a checked quote",
                                         where="page 3")]
    from phmsa_kg.facts.models import NarrativeFinding, NarrativeReadingFact
    from phmsa_kg.ids import finding_iri

    first = facts.incidents[0].iri  # a made-up finding and reading, as after the read-all decision
    facts.findings = [NarrativeFinding(iri=finding_iri(first, "narrative-v1", 0), incident_iri=first,
                                       type="action_taken", quote="A made-up sentence.", start=0, end=19,
                                       run="20261120T140311Z-a1b2", model="claude-haiku-5-5",
                                       prompt_version="narrative-v1")]
    facts.readings = [NarrativeReadingFact(incident_iri=first, category="CORROSION FAILURE",
                                           run="20261120T140311Z-a1b2", model="claude-haiku-5-5",
                                           prompt_version="narrative-v1")]
    return facts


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


_DECADE_SUFFIXES = ["UNKWN", "PRE1940", "194049", "195059", "196069", "197079", "198089", "199099", "200009", "201019",
                    "202029"]
ANNUAL_HL_COLUMNS = ["DATAFILE_AS_OF", "REPORT_YEAR", "REPORT_NUMBER", "SUPPLEMENTAL_NUMBER", "OPERATOR_ID",
                     "PARTA2NAMEOFCOMP", "PARTA5COMMODITY", "INTER_INTRA", "STATE_NAME", "PARTIUNKWN", "PARTIPRE20",
                     "PARTI192029", "PARTI193039", "PARTI194049", "PARTI195059", "PARTI196069", "PARTI197079",
                     "PARTI198089", "PARTI199099", "PARTI200009", "PARTI201019", "PARTI202029", "PARTITOTAL"]
ANNUAL_GT_COLUMNS = ["DATAFILE_AS_OF", "REPORT_YEAR", "REPORT_NUMBER", "SUPPLEMENTAL_NUMBER", "OPERATOR_ID",
                     "PARTA2NAMEOFCOMP", "PARTA5COMMODITY", "INTER_INTRA", "STATE_NAME", "PARTJTTOTAL",
                     *[f"{part}{suffix}" for part in ("PARTJTON", "PARTJGONA", "PARTJGONB", "PARTJGONC", "PARTJGOFF")
                       for suffix in [*_DECADE_SUFFIXES, "TOTAL"]]]  # the Part J columns the reader uses
_MATERIAL_CODES = ["CPB", "CPC", "CUB", "CUC", "CI", "WI", "P", "C", "O"]
_ANNUAL_IDENTITY = ["DATAFILE_AS_OF", "REPORT_YEAR", "REPORT_NUMBER", "SUPPLEMENTAL_NUMBER", "OPERATOR_ID",
                    "PARTA2NAMEOFCOMP", "PARTA5COMMODITY"]
ANNUAL_HL_D_COLUMNS = [*_ANNUAL_IDENTITY, *[f"PARTDON{code}" for code in ["CPB", "CPC", "CUB", "CUC", "CUP", "CUO"]],
                       "PARTDONTOTAL", "PARTDTOTALMILES"]  # the Part D columns the reader uses, in Parts A to E
TYPE_C_COLUMNS = [*[f"PARTDGONTC{code}" for code in _MATERIAL_CODES], "PARTDGONCTOTAL"]  # may be missing before 2022
ANNUAL_GT_D_COLUMNS = [*_ANNUAL_IDENTITY, "PARTDTTOTAL",
                       *[f"PARTDTON{code}" for code in _MATERIAL_CODES], "PARTDTONTOTAL",
                       *[f"PARTDGONT{kind}{code}" for kind in "ABC" for code in _MATERIAL_CODES],
                       *[f"PARTDGON{kind}TOTAL" for kind in "AB"], "PARTDGONCTOTAL", "PARTDGOFFTOTAL"]  # Parts A to D
ANNUAL_PEOPLE_COLUMNS = ["DATAFILE_AS_OF", "REPORT_YEAR", "REPORT_NUMBER", "SUPPLEMENTAL_NUMBER", "OPERATOR_ID",
                         "PARTNPREPNAME", "PARTNPREPTITLE", "PARTNPREPEMAIL", "PARTNPREPPHONE", "PARTOPREPSENAME",
                         "PARTOPREPSETITLE", "PARTOPREPSEEMAIL", "PARTOPREPSETELE"]  # Part N to O: who filed and signed


def _annual_row(columns: list[str], operator: int | None, state: str, cells: dict) -> dict:
    """A Part I or Part J row: every column blank unless set. A blank REPORT_YEAR is filled in by `write_annual`."""
    return {column: None for column in columns} | {
        "DATAFILE_AS_OF": "2026-01-01", "REPORT_NUMBER": str(operator), "SUPPLEMENTAL_NUMBER": 0,
        "OPERATOR_ID": operator, "INTER_INTRA": "INTERSTATE", "STATE_NAME": state} | cells


def i_row(operator: int | None, state: str, **cells) -> dict:
    """One row of a hazardous liquid annual report's Part I (miles by decade installed)."""
    return _annual_row(ANNUAL_HL_COLUMNS, operator, state, cells)


def j_row(operator: int | None, state: str, **cells) -> dict:
    """One row of a gas annual report's Part J (miles by decade installed)."""
    return _annual_row(ANNUAL_GT_COLUMNS, operator, state, cells)


def hl_d_row(operator: int | None, **cells) -> dict:
    """One row of a hazardous liquid annual report's Parts A to E: miles by material (Part D has no state)."""
    return _annual_row(ANNUAL_HL_D_COLUMNS, operator, "", cells)


def gt_d_row(operator: int | None, **cells) -> dict:
    """One row of a gas annual report's Parts A to D: miles by material (Part D has no state)."""
    return _annual_row(ANNUAL_GT_D_COLUMNS, operator, "", cells)


def write_annual(directory: Path, year: int, hl: list[dict] | None = None, gt: list[dict] | None = None,
                 hl_d: list[dict] | None = None, gt_d: list[dict] | None = None,
                 gt_d_without: list[str] = ()) -> None:
    """Both annual-report workbooks for one year, laid out as PHMSA's are: two title rows, then the header row. Each
    has the sheets the readers use (Part I or J, Part D, and Part N to O, whose people columns are empty), with no
    rows unless given. `gt_d_without` leaves columns out of the gas Part D header, as before 2022 some were."""
    import openpyxl

    for name, prefix, sheets in (
            (f"annual_hazardous_liquid_{year}.xlsx", "HL AR", (("HL AR Part I", ANNUAL_HL_COLUMNS, hl or []),
                                                               ("HL AR Part A to E", ANNUAL_HL_D_COLUMNS, hl_d or []))),
            (f"annual_gas_transmission_gathering_{year}.xlsx", "GT AR",
             (("GT AR Part J", ANNUAL_GT_COLUMNS, gt or []),
              ("GT AR Part A to D", [c for c in ANNUAL_GT_D_COLUMNS if c not in gt_d_without], gt_d or [])))):
        workbook = openpyxl.Workbook()
        worksheets = []
        for sheet, columns, rows in sheets:
            worksheet = workbook.active if not worksheets else workbook.create_sheet()
            worksheet.title = sheet
            worksheets.append((worksheet, columns, rows))
        people = workbook.create_sheet(f"{prefix} Part N to O")
        for part, header, _ in (*worksheets, (people, ANNUAL_PEOPLE_COLUMNS, [])):
            part.append(["One Report can have both Interstate and Intrastate and multiple States"])
            part.append(["Records sorted by REPORT_YEAR, OPERATOR_ID, PARTA5COMMODITY, REPORT_NUMBER."])
            part.append(header)
        for worksheet, columns, rows in worksheets:
            for row in rows:
                worksheet.append([year if column == "REPORT_YEAR" and row[column] is None else row[column]
                                  for column in columns])
        workbook.save(Path(directory) / name)


def make_incident(system: str, *, gathering_type: str | None = None, line_pipe: bool = True, year: int = 2024,
                  state: str | None = "TX", operator: int = 1):
    """An incident with the fields the mileage link reads; `system` is hl, gt, gg or ungs."""
    from datetime import date

    from phmsa_kg.facts.models import Incident
    from phmsa_kg.ids import cause_iri, incident_iri, operator_iri

    file = "hl" if system == "hl" else "gt"
    return Incident(iri=incident_iri(file, "1"), file=file, system=system, report_number="1",
                    operator_iri=operator_iri(operator), date=date(year, 6, 1), state=state, line_pipe=line_pipe,
                    cause_iri=cause_iri("CORROSION FAILURE"), fatalities=0, injuries=0, cost_1984=0.0,
                    barrels=None, hvl=False, fire=False, explosion=False, phmsa_significant_flag=False,
                    gathering_type=gathering_type)


ANALYTICS_CORROSION = ("CORROSION FAILURE", "EXTERNAL CORROSION")  # a cause: its category and its sub-cause
ANALYTICS_EXCAVATION = ("EXCAVATION DAMAGE", "EXCAVATION DAMAGE BY THIRD PARTY")


def analytics_incident(report: str, operator: int, cause: tuple[str, str], day, system: str = "hl"):
    """An incident for the graph analytics tests: `cause` is a (category, sub-cause) pair and `day` a date."""
    from phmsa_kg.facts.models import Incident
    from phmsa_kg.ids import cause_iri, incident_iri, operator_iri

    return Incident(iri=incident_iri(system, report), file=system, system=system, report_number=report,
                    operator_iri=operator_iri(operator), date=day, state="TX", line_pipe=True,
                    cause_iri=cause_iri(*cause), fatalities=0, injuries=0, cost_1984=0.0, barrels=None, hvl=False,
                    fire=False, explosion=False, phmsa_significant_flag=False)


ANALYTICS_CORROSION_CONTROL, ANALYTICS_DAMAGE_PREVENTION, ANALYTICS_REPORTING = (
    "Corrosion Control", "Damage Prevention", "Reporting")  # violation categories
# Each operator's cases opened 2019 to 2021, as (violation category, assessed penalty): 0 is an assessed penalty of
# nothing, and None is no assessment. 19 of the penalties are above 0, from 1,000 to 19,000.
ANALYTICS_EARLIER_CASES = {
    101: [(ANALYTICS_CORROSION_CONTROL, penalty) for penalty in (1000, 2000, 3000)],
    102: [(ANALYTICS_CORROSION_CONTROL, penalty) for penalty in (4000, 5000, 6000)],
    103: [(ANALYTICS_CORROSION_CONTROL, penalty) for penalty in (7000, 8000, 0)],
    201: [(ANALYTICS_DAMAGE_PREVENTION, penalty) for penalty in (9000, 10000, 11000)],
    202: [(ANALYTICS_DAMAGE_PREVENTION, penalty) for penalty in (12000, 13000, 14000)],
    203: [(ANALYTICS_DAMAGE_PREVENTION, penalty) for penalty in (15000, 16000)],
    301: [(ANALYTICS_CORROSION_CONTROL, 17000), (ANALYTICS_CORROSION_CONTROL, 18000), (ANALYTICS_REPORTING, 19000)],
    302: [(ANALYTICS_REPORTING, None)] * 3}
# One later case each, opened in 2022, for six of the operators: the assessed penalty. Each alleges a Reporting
# violation, which would change a profile if it were counted.
ANALYTICS_LATER_CASES = {101: 50000, 102: 18000, 201: 250000, 202: 17999, 301: 0, 302: 5000}


def analytics_case(cpf: str, operator: int, opened, category: str, penalty: float | None, final_order=None):
    """An enforcement case with one alleged violation, in `category`. `penalty` is the assessed penalty, known from the
    date of its final order: 30 days after the case opened unless `final_order` says otherwise."""
    from datetime import timedelta

    from phmsa_kg.facts.models import AllegedViolation, Case
    from phmsa_kg.ids import case_iri, category_iri, operator_iri, violation_iri

    return Case(iri=case_iri(cpf), cpf=cpf, operator_iri=operator_iri(operator),
                case_type="Notice of Probable Violation", opened=opened, assessed_penalty=penalty,
                final_order=final_order or opened + timedelta(days=30),
                violations=[AllegedViolation(iri=violation_iri(cpf, "195.402"), case_iri=case_iri(cpf),
                                             citation="195.402", section_number=None, paragraph=None,
                                             category_iri=category_iri(category))])


def analytics_facts(system: str = "hl", enforcement: bool = False):
    """Three operators whose six incidents are all external corrosion (101 to 103), three whose six are all excavation
    damage (201 to 203), and one with three corrosion incidents (301). Every incident is dated 2016 to 2021.
    The sections are all in Part 195: §195.3 is referred to by each of the other four, and §195.10 by two of them.

    With `enforcement`, the operators have cases (`ANALYTICS_EARLIER_CASES`, then `ANALYTICS_LATER_CASES`), each with
    one alleged violation, and a new operator, 302, has three cases and no incidents. Operators 101 to 103 have
    the same profile (corrosion; Corrosion Control), as do 201 to 203 (excavation damage; Damage Prevention), and
    301 is near the first three."""
    from datetime import date

    from phmsa_kg.facts.models import Category, Cause, FactSet, Operator, Section
    from phmsa_kg.ids import category_iri, cause_iri, operator_iri, section_iri

    causes = []
    for category, detail in (ANALYTICS_CORROSION, ANALYTICS_EXCAVATION):
        causes += [Cause(iri=cause_iri(category), label=category),
                   Cause(iri=cause_iri(category, detail), label=detail, broader_iri=cause_iri(category))]
    groups = {101: ANALYTICS_CORROSION, 102: ANALYTICS_CORROSION, 103: ANALYTICS_CORROSION,
              201: ANALYTICS_EXCAVATION, 202: ANALYTICS_EXCAVATION, 203: ANALYTICS_EXCAVATION,
              301: ANALYTICS_CORROSION}
    incidents = [analytics_incident(f"{operator}{n}", operator, cause, date(2016 + n, 3, 1), system)
                 for operator, cause in groups.items() for n in range(3 if operator == 301 else 6)]
    refers = {"195.3": [], "195.10": ["195.3"], "195.20": ["195.3", "195.10"], "195.30": ["195.3", "195.10"],
              "195.40": ["195.3"]}
    cases = []
    if enforcement:
        cases = [analytics_case(f"{operator}-{n}", operator, date(2018 + n, 5, 1), category, penalty)
                 for operator, earlier in ANALYTICS_EARLIER_CASES.items()
                 for n, (category, penalty) in enumerate(earlier, start=1)]
        cases += [analytics_case(f"{operator}-later", operator, date(2022, 3, 1), ANALYTICS_REPORTING, penalty)
                  for operator, penalty in ANALYTICS_LATER_CASES.items()]
    return FactSet(
        operators=[Operator(iri=operator_iri(o), operator_id=o, name=f"OPERATOR {o}")
                   for o in [*groups, *([302] if enforcement else [])]],
        causes=causes, incidents=incidents, cases=cases,
        categories=[Category(iri=category_iri(name), label=name) for name in
                    (ANALYTICS_CORROSION_CONTROL, ANALYTICS_DAMAGE_PREVENTION, ANALYTICS_REPORTING)
                    if enforcement],
        sections=[Section(iri=section_iri(number), number=number, part=195, title=f"Section {number}",
                          refers_to=targets) for number, targets in refers.items()])


@pytest.fixture
def tiny_facts_with_cases(tiny_facts):
    """tiny_facts plus sections 195.452 and 195.402 and one case with three alleged violations: 195.452(h), 195.402(a)
    and 49 U.S.C. 60118 (which names no section)."""
    from datetime import date

    from phmsa_kg.facts.models import AllegedViolation, Case, Section
    from phmsa_kg.ids import case_iri, section_iri, violation_iri

    facts = tiny_facts.model_copy(deep=True)
    facts.sections = [Section(iri=section_iri("195.452"), number="195.452", part=195, title="Pipeline integrity."),
                      Section(iri=section_iri("195.402"), number="195.402", part=195, title="Procedures manual.")]
    cpf = "3-2020-5001"
    facts.cases = [Case(
        iri=case_iri(cpf), cpf=cpf, operator_iri=facts.operators[0].iri, case_type="Notice of Probable Violation",
        opened=date(2020, 2, 3),
        violations=[AllegedViolation(iri=violation_iri(cpf, citation), case_iri=case_iri(cpf), citation=citation,
                                     section_number=number, paragraph=paragraph, category_iri=None)
                    for citation, number, paragraph in (("195.452(h)", "195.452", "(h)"),
                                                        ("195.402(a)", "195.402", "(a)"),
                                                        ("49 U.S.C. 60118", None, None))])]
    return facts


@pytest.fixture(autouse=True)
def _private_files_stay_out(monkeypatch, tmp_path_factory):
    """No test reads the maintainer's private files, the name review list among them: a test that needs one writes it
    in its own private folder."""
    monkeypatch.setattr(config, "PRIVATE_DIR", tmp_path_factory.mktemp("private"))


@pytest.fixture(autouse=True)
def _llm_files_stay_in_tmp(monkeypatch, tmp_path_factory):
    """No test writes the shared usage log, the traces, the result cache or the refusals file."""
    cache = tmp_path_factory.mktemp("llm-cache")
    monkeypatch.setenv("PHMSA_KG_CACHE_DIR", str(cache))
    from phmsa_kg.llm import spend

    monkeypatch.setattr(spend, "USAGE_LOG", cache / "llm-usage.jsonl")
