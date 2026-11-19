"""The domain MCP server over a stand-in driver, through the SDK's in-memory client."""

import asyncio
import json
import time
from datetime import date
from types import SimpleNamespace

import pytest
import yaml
from conftest import analytics_facts
from mcp import Client

from phmsa_kg import config
from phmsa_kg.facts.models import AllegedViolation
from phmsa_kg.ids import incident_iri, operator_iri, risk_iri, violation_iri
from phmsa_kg.load.neo4j_loader import load, save_assessments, save_communities, to_rows
from phmsa_kg.mcp_server import graph_tools, guards
from phmsa_kg.mcp_server.graph_tools import (
    BUILD,
    COMMUNITY_DATES,
    CASES_BY_TYPE,
    COMMUNITY_LATEST,
    COMMUNITY_MEMBERS,
    FIND_OPERATOR,
    LOOKALIKE_DATES,
    RANK,
    RANK_DATES,
    GraphTools,
)
from phmsa_kg.mcp_server.server import build_server

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())
TOOLS = {"rank_operators", "explain_score", "incident_rates", "incident_counts", "operator_communities",
         "similar_operators", "operator_community", "cited_sections", "operator_profile", "enforcement_history",
         "find_operator"}
ARGUMENTS = {  # the smallest valid call of every tool
    "rank_operators": {"state": "TX", "system": "hl"},
    "explain_score": {"operator_id": 7, "state": "TX", "system": "hl"},
    "incident_rates": {"dimension": "decade", "system": "hl", "state": "TX"},
    "incident_counts": {"field": "manufacturer", "system": "hl"},
    "operator_communities": {"system": "hl"},
    "similar_operators": {"operator_id": 7},
    "operator_community": {"operator_id": 7, "system": "hl"},
    "cited_sections": {"cause_category": "CORROSION FAILURE", "system": "hl"},
    "operator_profile": {"operator_id": 7, "state": "TX", "system": "hl"},
    "enforcement_history": {"operator_id": 7},
    "find_operator": {"name": "acme"},
}
PART_2 = {"sections_for_topic", "follow_references", "section_text", "check_significance", "narrative_evidence",
          "search_narratives", "describe_record", "sparql"}  # tested in test_mcp_rules.py and test_mcp_narratives.py
AGENTS = {"cypher", "save_investigation", "recall_investigations"}  # tested in test_mcp_client.py and test_memory.py
EVIDENCE_KEYS = {"tool", "arguments", "build_id", "values", "sources", "retrieved_at"}
NOT_DATED = {BUILD, COMMUNITY_MEMBERS, FIND_OPERATOR, RANK_DATES, COMMUNITY_DATES, LOOKALIKE_DATES}  # nothing dated, or every date


class ReadDriver:
    """A driver that allows read transactions only, answers each query with the rows given for it, and keeps what it
    was asked. It raises when a query runs outside `execute_read`, and has no way to write."""

    def __init__(self, rows: dict[str, list[dict]] | None = None, fail: Exception | None = None, delay: float = 0.0):
        self.rows = rows or {}
        self.fail = fail
        self.delay = delay
        self.asked: list[tuple[str, dict]] = []
        self.timeouts: list[float | None] = []
        self._reading = False

    def session(self, **settings):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute_read(self, work):
        self.timeouts.append(getattr(work, "timeout", None))
        self._reading = True
        try:
            return work(self)
        finally:
            self._reading = False

    def run(self, query, *args, **kwargs):
        assert self._reading, "a query ran outside a read transaction"
        assert not args, "parameters go by name, so the tests can see them"
        self.asked.append((query, kwargs))
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise self.fail
        return StubResult(self.rows.get(query, []))


class StubResult:
    """A query's rows, read as the driver's Result reads them: all at once, or the first n records."""

    def __init__(self, rows: list[dict]):
        self.rows = rows

    def data(self) -> list[dict]:
        return self.rows

    def fetch(self, n: int) -> list:
        return [SimpleNamespace(data=lambda row=row: row) for row in self.rows[:n]]


def call(server, name, arguments=None):
    async def go():
        async with Client(server) as client:
            return await client.call_tool(name, arguments or {})
    return asyncio.run(go())


def list_tools(server):
    async def go():
        async with Client(server) as client:
            return (await client.list_tools()).tools
    return asyncio.run(go())


def text_of(result) -> str:
    return " ".join(block.text for block in result.content if block.type == "text")


def test_server_lists_the_graph_tools_with_strict_schemas():
    tools = {tool.name: tool for tool in list_tools(build_server(ReadDriver()))}

    assert set(tools) == TOOLS | PART_2 | AGENTS
    for name, tool in tools.items():
        schema = tool.input_schema
        assert schema["type"] == "object" and schema["additionalProperties"] is False, name
        assert tool.description and tool.output_schema, name
        if name in TOOLS:
            assert "as_of" in schema["properties"] and "as_of" not in schema.get("required", []), name
            assert schema["properties"]["as_of"].get("format") == "date", name
    assert tools["incident_rates"].input_schema["properties"]["dimension"]["enum"] == ["decade", "material"]
    assert tools["incident_counts"].input_schema["properties"]["field"]["enum"] == ["manufacturer", "cause",
                                                                                      "material"]
    assert tools["rank_operators"].input_schema["properties"]["system"]["enum"] == ["hl", "gt"]
    assert set(tools["rank_operators"].input_schema["required"]) == {"state", "system"}


def test_an_argument_a_tool_does_not_name_is_an_error():
    result = call(build_server(ReadDriver()), "rank_operators", {**ARGUMENTS["rank_operators"], "flag": True})

    assert result.is_error


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_every_result_is_an_evidence_item_without_an_id(name):
    result = call(build_server(ReadDriver()), name, ARGUMENTS[name])

    assert not result.is_error, text_of(result)
    item = result.structured_content
    assert set(item) == EVIDENCE_KEYS and "evidence_id" not in json.dumps(item)
    assert item["tool"] == name and item["arguments"]["as_of"] == "2026-08-31"
    assert item["build_id"] == "unknown"  # the stand-in graph holds no build
    assert isinstance(item["sources"], list) and item["retrieved_at"].endswith(("Z", "+00:00"))
    assert "phmsa_significant_flag" not in json.dumps(item) and "SIGNIFICANT" not in json.dumps(item)


def test_the_build_id_is_the_graphs():
    driver = ReadDriver({BUILD: [{"id": "all-20261101T000000Z"}]})

    item = call(build_server(driver), "operator_communities", ARGUMENTS["operator_communities"]).structured_content

    assert item["build_id"] == "all-20261101T000000Z"


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_every_query_runs_in_a_read_transaction(name):
    driver = ReadDriver()

    result = call(build_server(driver), name, ARGUMENTS[name])

    assert not result.is_error, text_of(result)  # a query outside `execute_read` would have raised
    assert driver.asked and driver.timeouts and set(driver.timeouts) == {guards.TIMEOUT}


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_as_of_is_passed_to_every_query(name):
    driver = ReadDriver()

    result = call(build_server(driver), name, {**ARGUMENTS[name], "as_of": "2020-12-31"})

    assert result.structured_content["arguments"]["as_of"] == "2020-12-31"
    for query, params in driver.asked:
        if query not in NOT_DATED:
            assert params.get("as_of") == date(2020, 12, 31), query


def test_mileage_year_is_the_last_report_already_due_for_the_system():
    # the same year as the ranking uses: gas files by March 15, hazardous liquid by June 15, of the next year
    assert (graph_tools.mileage_year(date(2021, 12, 31), "gt"), graph_tools.mileage_year(date(2021, 12, 31), "hl")) \
        == (2020, 2020)
    assert (graph_tools.mileage_year(date(2022, 4, 1), "gt"), graph_tools.mileage_year(date(2022, 4, 1), "hl")) \
        == (2021, 2020)
    assert graph_tools.mileage_year(date(2026, 8, 31), "hl") == graph_tools.mileage_year(date(2026, 8, 31), "gt") == 2025


def test_saved_analytics_are_read_at_the_latest_date_before_as_of():
    # the saved dates are 2020-12-31 and 2021-12-31: asked as of 2021-06-30, only the first may be read
    assert "a.as_of <= $as_of" in RANK and "c.as_of <= $as_of" in graph_tools.COMMUNITY
    assert "saved.as_of <= $as_of" in graph_tools.LOOKALIKES

    ranked = {"iri": "id/risk/x", "as_of": "2020-12-31", "model_version": "risk-test", "rank": 1, "operator_id": 7,
              "operator": "ACME", "operator_iri": operator_iri(7), "score": 1.5, "top_factors": ["enforcement_rate"],
              "miles": 10.0, "sig_count": 1, "sig_rate": 0.1, "enforcement_rate": 0.2}
    driver = ReadDriver({RANK: [ranked]})
    item = GraphTools(driver).rank_operators("TX", "hl", as_of=date(2021, 6, 30))
    assert item.values["as_of"] == "2020-12-31" and item.values["found"] is True
    assert [params["as_of"] for query, params in driver.asked if query == RANK] == [date(2021, 6, 30)]

    # nothing saved on or before the date: not found, and the dates that are saved
    driver = ReadDriver({RANK_DATES: [{"as_of": "2021-12-31"}, {"as_of": "2022-12-31"}]})
    item = GraphTools(driver).rank_operators("TX", "hl", as_of=date(2019, 1, 1))
    assert item.values == {"found": False, "state": "TX", "system": "hl", "saved_dates": ["2021-12-31", "2022-12-31"]}
    assert item.sources == []
    driver = ReadDriver({COMMUNITY_DATES: [{"as_of": "2021-12-31"}]})
    item = GraphTools(driver).operator_communities("hl", as_of=date(2019, 1, 1))
    assert item.values["found"] is False and item.values["saved_dates"] == ["2021-12-31"]


def test_a_slow_query_returns_an_error_result(monkeypatch):
    monkeypatch.setattr(guards, "TIMEOUT", 0.2)
    driver = ReadDriver(delay=2.0)
    started = time.monotonic()

    result = call(build_server(driver), "operator_communities", ARGUMENTS["operator_communities"])

    assert result.is_error and "longer than" in text_of(result)
    assert time.monotonic() - started < 1.5  # the call stopped waiting, and the session went on
    assert not call(build_server(ReadDriver()), "operator_communities", ARGUMENTS["operator_communities"]).is_error


def test_a_failing_query_is_an_error_result_and_the_session_goes_on():
    server = build_server(ReadDriver(fail=RuntimeError("the database fell over")))

    async def go():
        async with Client(server) as client:
            first = await client.call_tool("operator_communities", {"system": "hl"})
            second = await client.call_tool("operator_communities", {"system": "gt"})
            return first, second

    first, second = asyncio.run(go())
    assert first.is_error and second.is_error and "the database fell over" in text_of(first)


def test_no_secret_reaches_a_result_or_an_error(monkeypatch):
    secrets = {"NEO4J_PASSWORD": "sentinel-neo4j-password", "GRAPHDB_ADMIN_PASSWORD": "sentinel-admin-password",
               "GRAPHDB_READER_PASSWORD": "sentinel-reader-password", "ANTHROPIC_API_KEY": "sk-ant-sentinel-key"}
    for name, value in secrets.items():
        monkeypatch.setenv(name, value)
    message = ("Unable to connect to bolt://neo4j:sentinel-neo4j-password@localhost:7687; "
               "sentinel-admin-password sentinel-reader-password sk-ant-sentinel-key")
    server = build_server(ReadDriver(fail=RuntimeError(message)))

    result = call(server, "rank_operators", ARGUMENTS["rank_operators"])

    assert result.is_error
    shown = text_of(result) + json.dumps(result.structured_content)
    for value in secrets.values():
        assert value not in shown
    assert "Unable to connect" in shown  # the message is kept, the secrets are not
    assert guards.scrub_secrets(f"x {secrets['NEO4J_PASSWORD']} y") == "x [removed] y"
    monkeypatch.setenv("NEO4J_PASSWORD", "")
    assert guards.scrub_secrets("nothing to remove") == "nothing to remove"  # an empty value removes nothing


def test_a_long_result_is_truncated_and_says_so():
    rows = [{"iri": f"id/risk/{n}", "as_of": "2026-08-31", "model_version": "risk-test", "rank": n, "operator_id": n,
             "operator": f"OPERATOR {n} " + "X" * 300, "operator_iri": operator_iri(n), "score": 1.0,
             "top_factors": ["shrunk_sig_rate"], "miles": 1.0, "sig_count": 1, "sig_rate": 0.1,
             "enforcement_rate": 0.0} for n in range(1, 51)]
    result = call(build_server(ReadDriver({RANK: rows})), "rank_operators", {**ARGUMENTS["rank_operators"], "k": 50})

    item = result.structured_content
    assert len(json.dumps(item)) <= guards.MAX_RESULT_BYTES
    assert item["values"]["truncated"] is True
    units = item["values"]["units"]
    assert 0 < len(units) < 50 and [unit["rank"] for unit in units] == list(range(1, len(units) + 1))  # the first rows
    assert len(item["sources"]) <= guards.MAX_SOURCES
    short = call(build_server(ReadDriver({RANK: rows[:2]})), "rank_operators", ARGUMENTS["rank_operators"])
    assert "truncated" not in short.structured_content["values"]


def test_sources_are_unique_and_capped():
    rows = [{"iri": f"id/risk/{n}", "as_of": "2026-08-31", "model_version": "m", "rank": n, "operator_id": n,
             "operator": "A", "operator_iri": operator_iri(n), "score": 1.0, "top_factors": [], "miles": 1.0,
             "sig_count": 0, "sig_rate": 0.0, "enforcement_rate": 0.0} for n in range(1, 31)]

    item = GraphTools(ReadDriver({RANK: rows})).rank_operators("TX", "hl", k=30)

    assert len(item.sources) == guards.MAX_SOURCES == len(set(item.sources))


def operator_rows(*names: tuple[int, str, list[str]]) -> dict:
    return {FIND_OPERATOR: [{"iri": operator_iri(number), "operator_id": number, "name": name, "aliases": aliases}
                            for number, name, aliases in names]}


def test_find_operator_never_guesses_between_two_matches():
    driver = ReadDriver(operator_rows((1, "ACME PIPELINE CO", []), (2, "ACME PIPELINE, INC.", ["ACME PIPE LINES"]),
                                      (3, "ZENITH GAS", []), (4, "ACME PIPELINE CO OF TEXAS", [])))

    item = GraphTools(driver).find_operator("Acme  Pipeline")

    values = item.values
    assert values["ambiguous"] is True and "operator_id" not in values  # it never picks one
    assert [(c["operator_id"], c["matched"]) for c in values["candidates"]] == [
        (1, "words"), (2, "words"), (4, "words")]
    assert all(set(c) == {"operator_id", "iri", "name", "matched"} for c in values["candidates"])
    assert item.sources == [operator_iri(1), operator_iri(2), operator_iri(4)]


def test_find_operator_matches_the_name_then_an_alias_then_words_ignoring_case_and_punctuation():
    rows = operator_rows((1, "ACME PIPELINE CO", []), (2, "OTHER NAME INC", ["ACME PIPELINE, CO."]),
                         (3, "THE ACME PIPELINE COMPANY", []))

    found = GraphTools(ReadDriver(rows)).find_operator("acme pipeline co.").values

    assert [(c["operator_id"], c["matched"]) for c in found["candidates"]] == [(1, "name"), (2, "alias")]
    assert found["ambiguous"] is True  # an exact match and another match: still the caller's choice
    single = GraphTools(ReadDriver(operator_rows((1, "ACME PIPELINE CO", [])))).find_operator("ACME").values
    assert single["ambiguous"] is False and [c["operator_id"] for c in single["candidates"]] == [1]
    assert GraphTools(ReadDriver(rows)).find_operator("nothing like it").values == {
        "found": False, "candidates": [], "ambiguous": False}


def test_find_operator_reads_an_ampersand_as_the_word_and():
    rows = operator_rows((1, "A&B PIPELINE", []), (2, "C AND D GAS", []))
    found = GraphTools(ReadDriver(rows)).find_operator("A and B Pipeline").values
    assert [(c["operator_id"], c["matched"]) for c in found["candidates"]] == [(1, "name")]
    found = GraphTools(ReadDriver(rows)).find_operator("C&D Gas").values
    assert [(c["operator_id"], c["matched"]) for c in found["candidates"]] == [(2, "name")]


def test_find_operator_returns_ten_candidates_at_most():
    driver = ReadDriver(operator_rows(*[(n, f"ACME {n}", []) for n in range(1, 30)]))

    values = GraphTools(driver).find_operator("acme").values

    assert len(values["candidates"]) == 10 and values["ambiguous"] is True


def test_incident_rates_say_why_a_rate_is_missing():
    cq4 = (config.QUERIES_DIR / "cq4-material.cypher").read_text()
    rows = [{"material": "steel", "incidents": 10, "mile_years": 5000.0, "rate": 2.0},
            {"material": "plastic", "incidents": 0, "mile_years": 100.0, "rate": 0.0},
            {"material": "unknown", "incidents": 3, "mile_years": 0.0, "rate": None}]

    item = GraphTools(ReadDriver({cq4: rows})).incident_rates("material", "hl")

    groups = {row["material"]: row for row in item.values["rows"]}
    assert groups["steel"]["rate"] == 2.0 and groups["steel"]["rate_note"] is None
    assert groups["plastic"]["rate"] is None and "no plastic value" in groups["plastic"]["rate_note"]
    assert groups["unknown"]["rate"] is None and "no miles" in groups["unknown"]["rate_note"]
    assert "valve" in item.values["caveat"]  # the item involved is often not the pipe


@pytest.mark.neo4j
def test_tools_return_evidence(neo4j_driver):
    nodes, rels = to_rows(analytics_facts(enforcement=True), {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    save_assessments(neo4j_driver, [{
        "iri": risk_iri("risk-test", date(2021, 12, 31), "hl", 101, "TX"), "operator": operator_iri(101),
        "system": "hl", "state": "TX", "operator_id": 101, "as_of": date(2021, 12, 31), "rank": 1, "score": 3.5,
        "top_factors": ["enforcement_rate", "shrunk_sig_rate"], "model_version": "risk-test", "miles": 500.0,
        "sig_count": 2, "sig_rate": 0.4, "enforcement_rate": 0.25}])
    save_communities(neo4j_driver, [{"community": 1, "size": 3, "members": [101, 102, 103],
                                     "top_causes": [{"cause": "CORROSION FAILURE", "share": 1.0}]}], "hl",
                     date(2021, 12, 31))
    server = build_server(neo4j_driver)
    asked = {"as_of": "2021-12-31"}

    results = {name: call(server, name, {**ARGUMENTS[name], **asked}) for name in TOOLS}

    for name, result in results.items():
        assert not result.is_error, (name, text_of(result))
        item = result.structured_content
        assert set(item) == EVIDENCE_KEYS
        assert "phmsa_significant_flag" not in json.dumps(item)
    ranked = call(server, "rank_operators", {"state": "TX", "system": "hl", **asked}).structured_content
    assert ranked["values"]["units"][0]["operator_id"] == 101
    assert ranked["sources"] == [risk_iri("risk-test", date(2021, 12, 31), "hl", 101, "TX")]
    explained = call(server, "explain_score", {"operator_id": 101, "state": "TX", "system": "hl", **asked})
    assert [f["factor"] for f in explained.structured_content["values"]["factors"]] == [
        "enforcement_rate", "shrunk_sig_rate"]
    found = call(server, "find_operator", {"name": "operator 101"}).structured_content["values"]
    assert [c["operator_id"] for c in found["candidates"]] == [101]
    communities = call(server, "operator_communities", {"system": "hl", **asked}).structured_content["values"]
    assert communities["found"] is True and communities["communities"][0]["size"] == 3
    decade = call(server, "incident_rates", {"dimension": "decade", "system": "hl", **asked}).structured_content
    assert {row["decade"] for row in decade["values"]["rows"]} >= {"pre-1940", "2020s"}
    caused = call(server, "incident_rates", {"dimension": "decade", "system": "hl", "cause": "CORROSION FAILURE",
                                             **asked}).structured_content
    assert caused["arguments"]["cause"] == "CORROSION FAILURE"
    by_cause = call(server, "incident_counts", {"field": "cause", "system": "hl", **asked}).structured_content
    assert {row["value"]: row["incidents"] for row in by_cause["values"]["rows"]} == {
        "CORROSION FAILURE": 21, "EXCAVATION DAMAGE": 18}
    assert by_cause["values"]["total_incidents"] == 39 and by_cause["values"]["filled"] == 39


@pytest.mark.neo4j
def test_as_of_hides_later_incidents(neo4j_driver):
    nodes, rels = to_rows(analytics_facts(), {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    tools = GraphTools(neo4j_driver)

    everything = tools.operator_profile(101, "TX", "hl", as_of=date(2026, 8, 31)).values
    earlier = tools.operator_profile(101, "TX", "hl", as_of=date(2016, 12, 31)).values

    assert (everything["incidents"], earlier["incidents"]) == (6, 1)  # dated 2016 to 2021
    assert earlier["as_of"] == "2016-12-31" and incident_iri("hl", "1010") not in earlier["latest_significant"]


@pytest.mark.neo4j
def test_explain_score_uses_the_population_of_the_score(neo4j_driver):
    from datetime import timedelta

    from phmsa_kg.facts.models import Case, DecadeMileage, FactSet, Operator, Section
    from phmsa_kg.ids import case_iri, mileage_iri, section_iri

    causes = analytics_facts().causes
    unit = mileage_iri("hl", 101, 2021, "TX")
    facts = FactSet(operators=[Operator(iri=operator_iri(101), operator_id=101, name="OPERATOR 101")],
                    causes=causes, sections=[Section(iri=section_iri("195.402"), number="195.402", part=195,
                                                           title="Procedures")],
                    mileage=[DecadeMileage(iri=unit, system="hl", operator_iri=operator_iri(101), year=2021,
                                           state="TX", miles=500.0, onshore_miles=500.0)])
    cause = analytics_facts().incidents[0].cause_iri
    template = analytics_facts().incidents[0]
    linked = template.model_copy(update={"report_number": "L1", "iri": incident_iri("hl", "L1"),
                                         "date": date(2021, 3, 1), "mileage_unit_iri": unit})
    other = template.model_copy(update={"report_number": "N1", "iri": incident_iri("hl", "N1"), "line_pipe": False,
                                        "date": date(2021, 4, 1), "mileage_unit_iri": None})
    facts.incidents = [linked, other]
    scored = date(2021, 12, 31)
    edge = date(2016, 12, 31)  # the exact five-year mark: a case opened on or before it is outside the window

    def case(cpf, opened):
        return Case(iri=case_iri(cpf), cpf=cpf, operator_iri=operator_iri(101), case_type="NOPV", opened=opened,
                    violations=[AllegedViolation(iri=violation_iri(cpf, "195.402"), case_iri=case_iri(cpf),
                                                 citation="195.402", section_number="195.402", paragraph=None,
                                                 category_iri=None)])

    facts.cases = [case("before-mark", date(2016, 6, 1)), case("on-mark", edge), case("inside", edge + timedelta(1))]
    nodes, rels = to_rows(facts, {linked.iri: ["rule"], other.iri: ["rule"]}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    save_assessments(neo4j_driver, [{
        "iri": risk_iri("risk-test", scored, "hl", 101, "TX"), "operator": operator_iri(101),
        "system": "hl", "state": "TX", "operator_id": 101, "as_of": scored, "rank": 1, "score": 3.5,
        "top_factors": ["shrunk_sig_rate"], "model_version": "risk-test", "miles": 500.0,
        "sig_count": 1, "sig_rate": 0.4, "enforcement_rate": 0.25}])

    item = GraphTools(neo4j_driver).explain_score(101, "TX", "hl", as_of=scored)

    assert [row["iri"] for row in item.values["latest_significant"]] == [linked.iri]  # not the non-line-pipe one
    assert other.iri not in item.sources
    assert case_iri("inside") in item.sources
    assert case_iri("before-mark") not in item.sources and case_iri("on-mark") not in item.sources
    assert item.values["most_cited_sections"][0]["citations"] == 1  # only the one case inside the window


def test_an_operator_outside_every_community_at_the_latest_date_is_not_reported_as_nothing_saved():
    driver = ReadDriver({COMMUNITY_LATEST: [{"as_of": "2021-12-31", "operator": "ACME PIPELINE CO"}]})

    values = GraphTools(driver).operator_community(7, "hl", as_of=date(2022, 6, 30)).values

    assert values["found"] is False and values["in_community"] is False
    assert (values["operator"], values["as_of"]) == ("ACME PIPELINE CO", "2021-12-31")
    assert "saved_dates" not in values and "no community" in values["note"]
    assert COMMUNITY_DATES not in [query for query, _ in driver.asked]


def test_enforcement_history_names_an_operator_with_no_cases_in_the_window():
    empty = {"operator": "ACME PIPELINE CO", "case_type": None, "cases": 0, "proposed": None, "assessed": None}
    values = GraphTools(ReadDriver({CASES_BY_TYPE: [empty]})).enforcement_history(7, 2016).values

    assert (values["operator"], values["cases"], values["cases_by_type"]) == ("ACME PIPELINE CO", 0, {})
    assert GraphTools(ReadDriver()).enforcement_history(7, 2016).values["operator"] is None  # no such operator


def test_no_saved_communities_still_lists_the_saved_dates():
    driver = ReadDriver({COMMUNITY_LATEST: [{"as_of": None, "operator": "ACME PIPELINE CO"}],
                         COMMUNITY_DATES: [{"as_of": "2021-12-31"}]})

    values = GraphTools(driver).operator_community(7, "hl", as_of=date(2019, 1, 1)).values

    assert values == {"found": False, "saved_dates": ["2021-12-31"]}


@pytest.mark.neo4j
def test_operator_community_says_when_the_operator_is_unclustered_at_the_latest_date(neo4j_driver):
    nodes, rels = to_rows(analytics_facts(), {}, MAPPING)
    load(nodes, rels, neo4j_driver, MAPPING)
    save_communities(neo4j_driver, [{"community": 1, "size": 3, "members": [101, 102, 103],
                                     "top_causes": [{"cause": "CORROSION FAILURE", "share": 1.0}]}], "hl",
                     date(2020, 12, 31))
    save_communities(neo4j_driver, [{"community": 1, "size": 2, "members": [102, 103],
                                     "top_causes": [{"cause": "CORROSION FAILURE", "share": 1.0}]}], "hl",
                     date(2021, 12, 31))

    values = GraphTools(neo4j_driver).operator_community(101, "hl", as_of=date(2021, 12, 31)).values

    assert values["found"] is False and values["in_community"] is False
    assert (values["operator"], values["as_of"]) == ("OPERATOR 101", "2021-12-31")
    assert GraphTools(neo4j_driver).operator_community(102, "hl", as_of=date(2021, 12, 31)).values["found"] is True


def _isolate_secrets(monkeypatch, tmp_path, dotenv: str):
    for name in guards.SECRET_NAMES:
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text(dotenv)
    monkeypatch.setattr(config, "ROOT", tmp_path)


def test_a_secret_held_only_in_dotenv_is_scrubbed(monkeypatch, tmp_path):
    _isolate_secrets(monkeypatch, tmp_path, "NEO4J_PASSWORD=dotenv-neo4j-pw\nGRAPHDB_ADMIN_PASSWORD=dotenv-admin-pw\n"
                     "GRAPHDB_READER_PASSWORD=dotenv-reader-pw\nANTHROPIC_API_KEY=sk-ant-dotenv-key\n")
    message = "failed: dotenv-neo4j-pw dotenv-admin-pw dotenv-reader-pw sk-ant-dotenv-key"

    assert guards.scrub_secrets(message) == "failed: [removed] [removed] [removed] [removed]"
    result = call(build_server(ReadDriver(fail=RuntimeError(message))), "rank_operators", ARGUMENTS["rank_operators"])
    assert result.is_error and "dotenv-" not in text_of(result) + json.dumps(result.structured_content)


def test_a_url_encoded_secret_is_scrubbed(monkeypatch, tmp_path):
    _isolate_secrets(monkeypatch, tmp_path, "NEO4J_PASSWORD=p@ss/w:rd x\nGRAPHDB_ADMIN_PASSWORD=a b&c\n")
    message = ("bolt://neo4j:p%40ss%2Fw%3Ard%20x@localhost:7687 and http://u:p%40ss/w%3Ard%20x@h "
               "and q=p%40ss%2Fw%3Ard+x and a+b%26c and a%20b%26c and a b&c")

    scrubbed = guards.scrub_secrets(message)

    assert "p%40ss" not in scrubbed and "%26c" not in scrubbed and "a+b" not in scrubbed and "a b&c" not in scrubbed
    assert scrubbed.count("[removed]") >= 6


def test_read_sessions_do_not_retry_a_timed_out_read():
    class Driver(ReadDriver):
        def session(self, **settings):
            self.settings = settings
            return self

    driver = Driver()
    GraphTools(driver).find_operator("acme")

    assert driver.settings == {"max_transaction_retry_time": guards.RETRY_TIME}
    assert guards.RETRY_TIME <= 1


def _operators(driver, *rows):
    with driver.session() as session:
        for number, name, aliases in rows:
            session.run("CREATE (:Operator {iri: $iri, operator_id: $id, name: $name, aliases: $aliases})",
                        iri=operator_iri(number), id=number, name=name, aliases=aliases).consume()


@pytest.mark.neo4j
def test_find_operator_keeps_an_alias_match_behind_many_shorter_names(neo4j_driver):
    _operators(neo4j_driver, *[(n, f"G{n} GAS", []) for n in range(1, 61)],
               (100, "A MUCH LONGER REGISTERED COMPANY NAME", ["GAS"]))

    values = GraphTools(neo4j_driver).find_operator("gas").values

    assert values["candidates"][0]["operator_id"] == 100 and values["candidates"][0]["matched"] == "alias"
    assert values["truncated"] is True and values["ambiguous"] is True


@pytest.mark.neo4j
def test_find_operator_limit_never_hides_a_whole_word_match_behind_substring_matches(neo4j_driver):
    _operators(neo4j_driver, *[(n, f"GASKET {n}", []) for n in range(1, 61)],
               (100, "A MUCH LONGER REGISTERED GAS COMPANY NAME", []))  # GASKET only contains "gas"

    values = GraphTools(neo4j_driver).find_operator("gas").values

    assert [c["operator_id"] for c in values["candidates"]] == [100]
    assert values["ambiguous"] is False and "truncated" not in values


@pytest.mark.neo4j
def test_find_operator_ignores_punctuation_in_the_stored_name(neo4j_driver):
    _operators(neo4j_driver, (1, "A.B.C. PIPELINE", []), (2, "MID-AMERICA PIPELINE", []), (3, "O'BRIEN GAS", []),
               (4, "SMITH & SONS", []), (5, "OTHER", ["O'BRIEN, INC."]))
    tools = GraphTools(neo4j_driver)

    assert [c["operator_id"] for c in tools.find_operator("ABC Pipeline").values["candidates"]] == [1]
    assert [c["operator_id"] for c in tools.find_operator("MidAmerica").values["candidates"]] == [2]
    assert [c["operator_id"] for c in tools.find_operator("OBrien").values["candidates"]] == [3, 5]
    assert [c["operator_id"] for c in tools.find_operator("Smith and Sons").values["candidates"]] == [4]
    assert [c["operator_id"] for c in tools.find_operator("smith sons").values["candidates"]] == [4]


@pytest.mark.neo4j
def test_find_operator_treats_an_ampersand_and_the_word_and_alike(neo4j_driver):
    _operators(neo4j_driver, (1, "A&B PIPELINE", []), (2, "C AND D GAS", []), (3, "E & F OIL", ["G&H"]),
               (4, "BANDERA PIPELINE", []))
    tools = GraphTools(neo4j_driver)

    assert [c["operator_id"] for c in tools.find_operator("A and B Pipeline").values["candidates"]] == [1]
    assert [c["operator_id"] for c in tools.find_operator("C&D Gas").values["candidates"]] == [2]
    assert [c["operator_id"] for c in tools.find_operator("E and F Oil").values["candidates"]] == [3]
    assert [c["operator_id"] for c in tools.find_operator("G and H").values["candidates"]] == [3]


@pytest.mark.neo4j
def test_similar_operators_uses_this_operators_latest_date(neo4j_driver):
    from phmsa_kg.load.neo4j_loader import save_similarities
    _operators(neo4j_driver, (1, "ONE", []), (2, "TWO", []), (3, "THREE", []))
    save_similarities(neo4j_driver, {1: [{"operator_id": 2, "similarity": 0.9}]}, date(2020, 12, 31))
    save_similarities(neo4j_driver, {3: [{"operator_id": 2, "similarity": 0.5}]}, date(2021, 12, 31))

    values = GraphTools(neo4j_driver).similar_operators(1, as_of=date(2021, 12, 31)).values

    assert values["found"] is True and values["as_of"] == "2020-12-31"
