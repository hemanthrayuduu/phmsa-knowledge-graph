"""The planner app, driven by Streamlit's AppTest over a stand-in orchestrator. No test calls the API or a database;
every sentence here is made up."""

import ast
import html
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from phmsa_kg import cli
from phmsa_kg.agents import orchestrator
from phmsa_kg.agents.allowance import Left, LimitReached
from phmsa_kg.agents.live import Job
from phmsa_kg.app import views

ROOT = Path(__file__).resolve().parent.parent
PLANNER = ROOT / "src" / "phmsa_kg" / "app" / "planner.py"
SECTION = "https://example.org/id/cfr/49/195.452"
OPERATOR = "https://example.org/id/operator/7"
CASE = "https://example.org/id/case/1/violation/0"
LEDGER = [
    {"evidence_id": "E1", "tool": "rank_operators", "arguments": {"state": "TX", "system": "hl"}, "build_id": "b-test",
     "values": {"units": []}, "sources": [OPERATOR], "retrieved_at": "2026-11-20T14:03:11+00:00"},
    {"evidence_id": "E2", "tool": "cited_sections", "arguments": {"operator_id": 7}, "build_id": "b-test",
     "values": {}, "sources": [CASE, SECTION], "retrieved_at": "2026-11-20T14:03:12+00:00"},
]
BRIEF = {
    "question": "Which units first?", "as_of": "2026-08-31", "build_id": "b-test", "caveats": ["A made-up caveat."],
    "removed_claims": ["Reason 2 for unit 1: a made-up claim that failed."], "investigation": None,
    "ranking": [{"rank": 1, "operator": "7", "operator_name": "ACME PIPELINE CO",
                 "reasons": [{"text": "A made-up reason with 2.41 incidents.", "evidence": ["E1"]}],
                 "rules_to_check": [{"section": "195.452", "why": "A made-up concern.", "evidence": ["E2"]}]}],
}
ANSWER = {
    "question": "How many?", "as_of": "2026-08-31", "build_id": "b-test", "caveats": [], "removed_claims": [],
    "investigation": None, "claims": [{"text": "A made-up fact.", "evidence": ["E1"]}],
    "result": {"kind": "number", "items": [], "value": 3.0},
}


def saved(result=BRIEF, saved_by="agent", earlier=False, iri="https://example.org/id/investigation/test-1"):
    return {"iri": iri, "question": result["question"], "setup": "multi", "as_of": "2026-08-31",
            "build_id": "b-test", "created_at": "2026-11-20T14:03:11+00:00", "saved_by": saved_by,
            "earlier_build": earlier, "result": result, "ledger": LEDGER}


RECORD = {"tool": "describe_record", "arguments": {"iri": CASE}, "build_id": "b-test", "sources": [CASE],
          "retrieved_at": "2026-11-20T14:03:13+00:00",
          "values": {"found": True, "kind": "violation", "properties": {"citation": "195.452(c)", "paragraph": "c"}}}


GRAPH = {"build_id": "b-test", "nodes": [
    {"id": "question", "kind": "question", "title": "This question", "facts": [], "main": True},
    {"id": OPERATOR, "kind": "operator", "title": "ACME PIPELINE CO", "facts": [["Operator ID", "7"]], "rank": 1, "main": True},
    {"id": "risk", "kind": "risk", "title": "Risk score 13.4", "main": True,
     "facts": [["Significant incidents", "6"], ["Miles of pipe", "415"]]},
    {"id": SECTION, "kind": "rule", "title": "Rule 195.452", "facts": [["Title", "Integrity management."]], "main": True}],
    "edges": [{"source": "risk", "target": OPERATOR, "says": "scores"}]}
OVERVIEW = {"incidents": 1234, "cases": 56, "rules": 78, "operators": 9, "states": {"hl": ["OK", "TX"], "gt": ["TX"]}}
BRIEF_IRI, ANSWER_IRI = "https://example.org/id/investigation/test-1", "https://example.org/id/investigation/test-2"
LISTED = [{"iri": BRIEF_IRI, "question": "Which units first?", "setup": "multi", "system": "hl", "state": "TX",
           "created_at": "2026-11-20T14:03:11+00:00"},
          {"iri": ANSWER_IRI, "question": "How many?", "setup": "single", "created_at": "2026-11-21T14:03:11+00:00"}]


@pytest.fixture
def stand_in(monkeypatch):
    """A stand-in orchestrator. `rows` is what each saved investigation opens as."""
    st.cache_data.clear()
    rows = {BRIEF_IRI: saved(), ANSWER_IRI: saved(ANSWER, iri=ANSWER_IRI)}
    monkeypatch.setattr(orchestrator, "spent", lambda: 1.25)
    monkeypatch.setattr(orchestrator, "overview", lambda: OVERVIEW)
    monkeypatch.setattr(orchestrator, "listed", lambda: LISTED)
    monkeypatch.setattr(orchestrator, "opened", rows.get)
    monkeypatch.setattr(orchestrator, "graph_of", lambda result, ledger: GRAPH)
    monkeypatch.setattr(orchestrator, "describe", lambda iri: RECORD)
    monkeypatch.setattr(orchestrator, "openable", lambda iri: iri != OPERATOR)
    monkeypatch.setattr(orchestrator, "ask", lambda *args, **kwargs: pytest.fail("a question was asked"))
    monkeypatch.setattr(orchestrator, "left", lambda visitor: pytest.fail("only a public copy has a limit"))
    monkeypatch.delenv(orchestrator.PUBLIC, raising=False)
    yield rows
    st.cache_data.clear()


@pytest.fixture
def app(stand_in):
    return AppTest.from_file(str(PLANNER), default_timeout=30).run()


@pytest.fixture
def public_app(monkeypatch, stand_in):
    monkeypatch.setenv(orchestrator.PUBLIC, "1")
    monkeypatch.setattr(orchestrator, "spent", lambda: pytest.fail("a public page shows no spend"))
    monkeypatch.setattr(orchestrator, "left", lambda visitor: Left(4, ""))
    return AppTest.from_file(str(PLANNER), default_timeout=30)


PROVEN = r"\bviolated\b|\bproven\b|in violation|non-?compliant"
INJECT = "![x](http://example.invalid/?q=1) and [link](http://example.invalid) and http://example.invalid/auto"
TAG = "<img src=x onerror=alert(1)>"


def live_markdown(text: str) -> list[str]:
    """What a markdown renderer would turn into an image, a link or an autolink (a backslash defuses each)."""
    return re.findall(r"(?<!\\)!\[|(?<!\\)\[[^\]]*\]\(|(?<!\\)https?:", text)


def pages_html(app) -> list[str]:
    """What `st.html` was given, without the page's own style sheet."""
    return [element.proto.body for element in app.get("html") if "<style>" not in element.proto.body]


def markdown(app) -> list[str]:
    found = [*app.markdown, *app.caption, *app.warning, *app.info, *app.title, *app.subheader, *app.header]
    return [str(element.value) for element in found] + [expander.label for expander in app.expander] + [
        button.label for button in app.button]


def shown(app) -> str:
    return "\n".join([*markdown(app), *map(html.unescape, pages_html(app)), *(str(element.value) for element in app.json)])


def press(app, label):
    next(button for button in app.button if button.label == label).click().run()
    return app


def answer_of(app, iri=BRIEF_IRI):
    st.cache_data.clear()  # the first page has already read the brief it shows
    app.session_state["open"] = {"iri": iri}
    return app.run()


def opener(app, iri):
    return next(button for button in app.button if button.label == f"Open {views.plain(views.short(iri))}")


# --- the first page ---

@pytest.mark.parametrize("public", [True, False])
def test_the_first_page_says_what_the_app_is_and_offers_a_first_step(request, public):
    app = request.getfixturevalue("public_app").run() if public else request.getfixturevalue("app")
    assert not app.exception
    assert [title.value for title in app.title] == ["See which US pipelines to inspect first, and why"]
    text = shown(app)
    assert "1,234 pipeline incidents" in text and "78 safety rules" in text  # the counts come from the graph
    assert [tab.label for tab in app.tabs] == ["Get a state’s inspection brief", "Ask your own question"]
    assert not next(button for button in app.button if button.label == "Show the brief").disabled
    assert "not a service of the US government" in text


def test_the_ready_brief_opens_and_the_page_leads_back(app):
    press(app, "Show the brief")
    assert not app.exception and app.title[0].value == views.plain("Texas, hazardous liquid: inspect these first")
    press(app, "Start over")
    assert app.title[0].value.startswith("See which")


def test_a_saved_answer_opens_from_the_first_page(app):
    press(app, "How many?")
    assert not app.exception and "A made-up fact." in shown(app)


def test_a_state_without_a_ready_brief_is_made_by_the_agents(monkeypatch, app):
    calls = []
    monkeypatch.setattr(orchestrator, "ask", lambda *args, **kwargs: calls.append(args) or live(BRIEF))
    app.selectbox[0].select("OK").run()
    assert not [button for button in app.button if button.label == "Show the brief"]
    press(app, "Make the brief")
    assert calls[0][3:] == ("OK", "hl") and calls[0][0] == orchestrator.question_for("OK", "hl")
    assert not app.exception and "ACME PIPELINE CO" in shown(app)


def test_only_a_copy_that_is_not_public_shows_the_maintainers_parts(app, public_app):
    assert "\\$1.25" in shown(app) and app.number_input and "Setup" in [box.label for box in app.selectbox]
    public = public_app.run()
    assert not public.exception and not public.number_input and "Setup" not in [box.label for box in public.selectbox]


def test_the_first_page_says_when_the_database_cannot_be_read(monkeypatch, public_app):
    def down():
        raise ConnectionError("no route")

    monkeypatch.setattr(orchestrator, "listed", down)
    app = public_app.run()
    assert not app.exception and any("can't be read" in warning.value for warning in app.warning)


# --- an answer ---

def test_a_saved_brief_shows_its_units_its_rules_and_its_evidence(app):
    answer_of(app)
    assert not app.exception
    text = shown(app)
    assert "ACME PIPELINE CO" in text and "6 significant incidents on 415 miles of pipe" in text
    assert "195.452" in text and "Integrity management" in text
    assert "A made-up reason with 2.41 incidents." in text and "A made-up caveat." in text
    assert "A made-up claim that failed" in text or "a made-up claim that failed" in text
    labels = [expander.label for expander in app.expander]
    assert labels == ["E1: Ranked the pipeline operators in Texas, hazardous liquid", "E2: Counted the rules cited after incidents of ?"]
    assert "saved by the agent" in text and "b-test" in text


def test_a_result_shows_as_one_number(app):
    answer_of(app, ANSWER_IRI)
    assert any('class="value">3<' in part for part in pages_html(app)) and "A made-up fact." in shown(app)


@pytest.mark.parametrize(("claims", "removed", "records", "says"), [
    (True, False, True, None), (True, False, False, "nothing in the graph that answers this"),
    (False, True, False, "no answer that passed the check"), (False, False, False, "nothing in the graph")])
def test_an_answer_with_no_single_result_says_what_there_is(monkeypatch, stand_in, app, claims, removed, records, says):
    stand_in[ANSWER_IRI] = saved({**ANSWER, "result": {"kind": "list", "items": [], "value": None},
                                  "claims": ANSWER["claims"] if claims else [], "removed_claims": ["x"] if removed else []},
                                 iri=ANSWER_IRI)
    monkeypatch.setattr(orchestrator, "graph_of", lambda result, ledger: GRAPH if records else {"nodes": [], "edges": []})
    found = [str(element.value) for element in answer_of(app, ANSWER_IRI).markdown]
    assert any(says in value for value in found) if says else "A made-up fact." in found[0]


def ai_facts(app) -> list[dict]:
    """The marks a program can read: the JSON-LD blocks of the page."""
    return [json.loads(found) for part in pages_html(app)
            for found in re.findall(r'<script type="application/ld\+json">(.*?)</script>', part, re.DOTALL)]


@pytest.mark.parametrize("iri", [BRIEF_IRI, ANSWER_IRI])
def test_every_answer_says_that_ai_wrote_it_to_people_and_to_programs(app, iri):
    assert not ai_facts(app)  # the first page is not an answer
    answer_of(app, iri)
    assert "Written by AI (Claude, from Anthropic). It can be wrong" in shown(app)
    [facts] = ai_facts(app)
    assert facts["@context"] == "https://schema.org" and facts["creditText"] == "Written by Claude, Anthropic's AI model"
    assert facts["digitalSourceType"] == "https://schema.org/TrainedAlgorithmicMediaDigitalSource"
    assert any(f'data-digital-source-type="{facts["digitalSourceType"]}"' in part for part in pages_html(app))


def test_an_answer_another_program_saved_is_not_called_claudes(stand_in, app):
    stand_in[BRIEF_IRI] = saved(saved_by="client")
    answer_of(app)
    assert "Written by AI. It can be wrong" in shown(app) and "creditText" not in ai_facts(app)[0]


def test_a_client_save_is_marked_and_an_earlier_build_is_said(stand_in, app):
    stand_in[ANSWER_IRI] = saved(ANSWER, "client", earlier=True, iri=ANSWER_IRI)
    text = shown(answer_of(app, ANSWER_IRI))
    assert "saved by an MCP client" in text and "earlier build" in text


def test_the_maintainer_can_open_the_investigations_of_an_operator(monkeypatch, app):
    monkeypatch.setattr(orchestrator, "recall", lambda operator_id, k=5: [saved(ANSWER, "client", iri=ANSWER_IRI)])
    app.number_input[0].set_value(7).run()
    press(app, "Recall saved investigations")
    press(app, "Open")
    assert not app.exception and "A made-up fact." in shown(app)


def test_a_source_opens_its_record(monkeypatch, app):
    asked = []
    monkeypatch.setattr(orchestrator, "describe", lambda iri: asked.append(iri) or RECORD)
    answer_of(app)
    assert not asked  # nothing is opened until it is asked for
    opener(app, CASE).click().run()
    assert asked == [CASE] and not app.exception
    assert "195.452(c)" in str([element.value for element in app.json])
    assert any("alleged" in str(element.value).lower() for element in app.caption)  # a violation record


def test_a_missing_record_says_so(monkeypatch, app):
    monkeypatch.setattr(orchestrator, "describe", lambda iri: {**RECORD, "values": {"found": False, "kind": "violation"}})
    answer_of(app)
    opener(app, CASE).click().run()
    assert "not found" in shown(app).lower()


def test_a_source_that_does_not_open_is_named_without_a_button(app):
    answer_of(app)
    assert [button.label for button in app.button if button.label.startswith("Open")] == [
        f"Open {views.plain(views.short(iri))}" for iri in (CASE, SECTION)]
    assert views.plain(views.short(OPERATOR)) in shown(app)


# --- a live question ---

def live(result=ANSWER):
    return {"kind": "answer", "result": result, "ledger": LEDGER, "cost": 0.0042, "seconds": 41.2}


def held(app):
    return orchestrator.follow(app.session_state["open"]["job"])


def asks(app, question="How many?"):
    app.text_area[0].set_value(question).run()
    return press(app, "Ask")


def test_a_live_answer_shows_with_its_time_and_cost(monkeypatch, app):
    calls = []
    monkeypatch.setattr(orchestrator, "ask", lambda *args, **kwargs: calls.append((args, kwargs)) or live())
    asks(app)
    assert len(calls) == 1 and calls[0][0][0] == "How many?"  # asked once, though the page runs again to show it
    text = shown(app)
    assert not app.exception and "A made-up fact." in text and "41 seconds, for 0.4 cents" in text


def test_the_page_shows_what_the_agents_do_as_they_do_it(monkeypatch, app):
    def ask(*args, tell, **kwargs):
        tell("plan", SimpleNamespace(steps=[1, 2]))
        tell("evidence", SimpleNamespace(tool="rank_operators", arguments={"state": "OK", "system": "hl"}))
        tell("write", None)
        raise orchestrator.AgentFailed("made up")  # a failure keeps the steps on the page

    monkeypatch.setattr(orchestrator, "ask", ask)
    text = shown(asks(app))
    assert "Planned the search in 2 steps" in text and "Ranked the pipeline operators in Oklahoma, hazardous liquid" in text


def test_a_reload_or_a_dropped_connection_comes_back_to_the_question(monkeypatch, app):
    calls, go = [], threading.Event()
    monkeypatch.setattr(orchestrator, "ask", lambda *args, **kwargs: calls.append(args) or go.wait(10) and live())
    app.text_area[0].set_value("How many?").run()
    name = orchestrator.begin("How many?")
    other = AppTest.from_file(str(PLANNER), default_timeout=30)  # a new session, which has only the page's address
    other.query_params["answer"] = name
    threading.Timer(0.5, go.set).start()
    other.run()
    assert not other.exception and "A made-up fact." in shown(other) and len(calls) == 1
    again = AppTest.from_file(str(PLANNER), default_timeout=30)
    again.query_params["answer"] = name
    assert "A made-up fact." in shown(again.run()) and len(calls) == 1  # the answer is still there


def test_an_address_of_an_answer_that_is_gone_says_so_on_the_first_page(stand_in):
    app = AppTest.from_file(str(PLANNER), default_timeout=30)
    app.query_params["answer"] = "made-up"
    app.run()
    assert not app.exception and app.title[0].value.startswith("See which")
    assert any("isn't kept any more" in info.value for info in app.info) and "answer" not in app.query_params


def test_start_over_gives_up_a_question_that_still_runs(monkeypatch, app):
    stopped, name = [], "made-up"
    monkeypatch.setattr(orchestrator, "stop", stopped.append)
    monkeypatch.setattr(orchestrator, "follow", lambda name: Job("How many?", done=done, failure=orchestrator.Stopped()))
    done = threading.Event()
    done.set()
    app.session_state["open"] = {"job": name}
    app.run()
    assert "given up" in shown(app)
    assert press(app, "Start over").title[0].value.startswith("See which") and stopped == [name]


def test_a_public_copy_counts_the_question_for_the_visitor(monkeypatch, public_app):
    calls = []
    monkeypatch.setattr(orchestrator, "ask", lambda *args, **kwargs: calls.append(kwargs) or live())
    app = public_app.run()
    assert "You have 4 live questions left today." in shown(app)
    asks(app)
    assert calls[0]["visitor"] and callable(calls[0]["tell"]) and held(app).answer["question"] == "How many?"


def test_the_visitor_is_the_address_the_proxy_added(monkeypatch, public_app):
    seen = []
    monkeypatch.setattr(orchestrator, "left", lambda visitor: seen.append(visitor) or Left(4, ""))
    monkeypatch.setattr(type(st.context), "headers", property(lambda self: {"X-Forwarded-For": "9.9.9.9, 1.2.3.4"}))
    public_app.run()
    assert set(seen) == {"1.2.3.4"}  # 9.9.9.9 is what the visitor wrote


def test_a_visitor_with_no_questions_left_is_told_why_and_can_still_open_the_ready_ones(monkeypatch, public_app):
    monkeypatch.setattr(orchestrator, "left", lambda visitor: Left(0, "You have used today's questions."))
    app = public_app.run()
    assert next(button for button in app.button if button.label == "Ask").disabled and app.text_area[0].disabled
    assert "You have used today's questions." in shown(app)
    assert not [option for option in app.selectbox[0].options if "ready to open" not in option]
    assert "ACME PIPELINE CO" in shown(press(app, "Show the brief"))


@pytest.mark.parametrize(("failure", "public", "says"), [
    (LimitReached("That was today's last question."), True, "today's last question"),
    (orchestrator.LiveQuestionsOff("Other visitors are asking."), True, "Other visitors are asking"),
    (orchestrator.NoApiKey("No API key at /a/path."), True, "aren't working right now"),
    (orchestrator.NoApiKey("No API key."), False, "No API key"),
    (orchestrator.BudgetExceeded("The log /a/path shows $9."), True, "more work than one question may use"),
    (orchestrator.BudgetExceeded("The next call would reach the $25 stop."), False, "25 stop"),
    (ValueError("/a/path"), True, "doesn't count as one of your questions"),
    (ValueError("made up"), False, "made up")])
def test_a_question_that_fails_says_why_and_leads_back(monkeypatch, request, failure, public, says):
    app = request.getfixturevalue("public_app").run() if public else request.getfixturevalue("app")

    def refuse(*args, **kwargs):
        raise failure

    monkeypatch.setattr(orchestrator, "ask", refuse)
    asks(app)
    assert not app.exception and not app.error
    assert any(says in warning.value for warning in app.warning)
    assert not public or "/a/path" not in shown(app)  # a stranger sees nothing of the machine
    monkeypatch.setattr(orchestrator, "ask", lambda *args, **kwargs: pytest.fail("asked again"))
    assert press(app, "Start over").title[0].value.startswith("See which")


# --- what no page may do ---

def test_rules_to_check_are_labeled_alleged(app):
    text = shown(answer_of(app))
    assert re.search(r"rules to check.*alleged violation", text, re.IGNORECASE | re.DOTALL)
    assert not re.search(PROVEN, text, re.IGNORECASE)


def imports_of(path: Path) -> set[str]:
    imported = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported |= {f"{node.module}.{alias.name}" for alias in node.names}
        elif isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
    return imported


def test_the_app_imports_nothing_but_the_orchestrator():
    planner = imports_of(PLANNER)
    assert {name for name in planner if name.startswith("phmsa_kg")} == {"phmsa_kg.agents.orchestrator",
                                                                       "phmsa_kg.app.picture", "phmsa_kg.app.views"}
    assert not {name for name in planner if name.split(".")[0] in ("anthropic", "neo4j", "mcp")}
    for part in ("views.py", "picture.py"):
        assert not {name for name in imports_of(PLANNER.parent / part) if name.startswith("phmsa_kg")}


def test_the_page_fetches_nothing_from_anywhere_else():
    for part in ("graph.js", "graph.css", "page.css"):
        text = (PLANNER.parent / part).read_text()
        assert not re.search(r"https?://(?!www\.w3\.org/)|\bfetch\(|@import|innerHTML", text), part


def test_the_launcher_binds_localhost():
    command = cli.app_command_line()
    assert command[1:3] == ["-m", "streamlit"] and command[3:5] == ["run", str(PLANNER)]
    pairs = dict(zip(command[5::2], command[6::2], strict=False))
    assert pairs == {"--server.address": "127.0.0.1", "--server.port": "8501", "--server.headless": "true",
                     "--browser.gatherUsageStats": "false"}
    assert "app:" in (ROOT / "Makefile").read_text() and "phmsa-kg app" in (ROOT / "Makefile").read_text()


def test_a_saved_ledger_is_read_by_code_only():
    from types import SimpleNamespace

    from phmsa_kg.mcp_server.memory import Memory

    graph = SimpleNamespace(_read=lambda work: ([{"ledger_json": '[{"evidence_id": "E1"}]'}], "b-test"))
    assert Memory(graph).ledger_of("i") == [{"evidence_id": "E1"}]
    assert Memory(SimpleNamespace(_read=lambda work: ([], "b-test"))).ledger_of("i") == []


HOSTILE = f"{INJECT} {TAG}"


def injected():
    brief = {**BRIEF, "question": HOSTILE, "caveats": [HOSTILE], "removed_claims": [HOSTILE],
             "ranking": [{"rank": 1, "operator": "7", "operator_name": HOSTILE,
                          "reasons": [{"text": HOSTILE, "evidence": ["E1"]}],
                          "rules_to_check": [{"section": HOSTILE, "why": HOSTILE, "evidence": ["E2"]}]}]}
    answer = {**ANSWER, "question": HOSTILE, "caveats": [HOSTILE], "removed_claims": [HOSTILE],
              "claims": [{"text": HOSTILE, "evidence": ["E1"]}]}
    items = [{"kind": "list", "items": [HOSTILE], "value": None}, {"kind": "ranking", "items": [HOSTILE] * 12, "value": None},
             {"kind": "text", "items": [], "value": HOSTILE}]
    return [brief, *({**answer, "result": result} for result in items)]


@pytest.mark.parametrize("which", range(4))
def test_model_client_and_record_text_never_renders_as_markdown_or_html(monkeypatch, stand_in, app, which):
    hostile = {**LEDGER[1], "arguments": {"cause_category": HOSTILE}}
    stand_in[ANSWER_IRI] = {**saved(injected()[which], "client", iri=ANSWER_IRI), "question": HOSTILE,
                            "ledger": [LEDGER[0], hostile, {**LEDGER[1], "evidence_id": "E3", "tool": HOSTILE}]}
    monkeypatch.setattr(orchestrator, "graph_of", lambda result, ledger: {**GRAPH, "nodes": [
        {**node, "title": HOSTILE, "facts": [[name, HOSTILE] for name, _ in node["facts"]]} for node in GRAPH["nodes"]]})
    monkeypatch.setattr(orchestrator, "describe", lambda iri: {**RECORD, "values": {
        "found": True, "kind": "case", "properties": {"note": HOSTILE}}})
    monkeypatch.setattr(orchestrator, "listed", lambda: [*LISTED[:1], {**LISTED[1], "question": HOSTILE}])
    st.cache_data.clear()
    app.run()
    written, made = markdown(app), pages_html(app)
    answer_of(app, ANSWER_IRI)
    opener(app, CASE).click().run()
    assert not app.exception
    written, made = written + markdown(app), made + pages_html(app)
    assert any("example.invalid" in value for value in written)  # the text is shown ...
    assert not [hit for value in written for hit in live_markdown(value)]  # ... but never as an image or a link,
    assert not [value for value in written if re.search(r"(?<!\\)<img", value)]  # or as a tag
    assert not [part for part in made if "<img" in part or "example.invalid" in part and "&lt;img" not in part]


@pytest.mark.parametrize("broken", [
    None, {"ranking": [{"rank": 1}]}, {"question": "No result key", "claims": None}, {"ranking": "x"}, "text"])
def test_a_malformed_client_save_does_not_take_the_page_down(stand_in, app, broken):
    stand_in[ANSWER_IRI] = {"iri": ANSWER_IRI, "question": "Broken?", "saved_by": "client", "result": broken,
                            "ledger": [{"tool": "x"}]}
    answer_of(app, ANSWER_IRI)
    assert not app.exception and (app.title or "can't be displayed" in shown(app))
    assert press(app, "Start over").title[0].value.startswith("See which")


def test_no_view_shows_a_violation_as_proven(monkeypatch, app):
    monkeypatch.setattr(orchestrator, "describe", lambda iri: {**RECORD, "values": {
        "found": True, "kind": "case", "properties": {"citation": "195.452(c)"}}})
    texts = [shown(app)]
    for iri in (BRIEF_IRI, ANSWER_IRI):
        answer_of(app, iri)
        texts.append(shown(app))
    answer_of(app)
    texts.append(shown(opener(app, CASE).click().run()))
    assert "195.452(c)" in texts[-1] and not re.search(PROVEN, "\n".join(texts), re.IGNORECASE)


@pytest.mark.parametrize("kind", ["case", "violation"])
def test_a_case_or_violation_record_is_labeled_alleged(monkeypatch, app, kind):
    monkeypatch.setattr(orchestrator, "describe", lambda iri: {**RECORD, "values": {
        "found": True, "kind": kind, "properties": {"citation": "x"}}})
    answer_of(app)
    before = [element.value for element in app.caption]
    opener(app, CASE).click().run()
    assert [element.value for element in app.caption if element.value not in before] == [views.RECORD_ALLEGED]


def test_a_repeated_source_does_not_clash_on_its_button_key(stand_in, app):
    stand_in[BRIEF_IRI] = {**saved(), "ledger": [{**LEDGER[1], "sources": [CASE, CASE]}]}
    assert not answer_of(app).exception


def test_the_record_cache_is_keyed_by_build_and_iri(stand_in, app):
    stand_in[BRIEF_IRI] = {**saved(), "ledger": [{**LEDGER[1], "build_id": "b-1", "sources": [CASE]},
                                                 {**LEDGER[1], "evidence_id": "E3", "build_id": "b-2", "sources": [CASE]}]}
    answer_of(app)
    for number in (0, 1):
        [button for button in app.button if button.label.startswith("Open ")][number].click().run()
    assert sorted(app.session_state["records"]) == [f"b-1|{CASE}", f"b-2|{CASE}"]


# --- the orchestrator, as the page uses it ---

def test_a_rejected_key_and_a_missing_key_have_their_own_messages(monkeypatch):
    import anthropic
    import httpx

    async def rejected(*args, **kwargs):
        response = httpx.Response(401, request=httpx.Request("POST", "https://example.invalid"))
        raise anthropic.AuthenticationError("invalid x-api-key", response=response, body=None)

    async def missing(*args, **kwargs):
        raise TypeError("Could not resolve authentication method")

    monkeypatch.setattr(orchestrator, "run_investigation", rejected)
    with pytest.raises(orchestrator.NoApiKey) as one:
        orchestrator.ask("q")
    monkeypatch.setattr(orchestrator, "run_investigation", missing)
    with pytest.raises(orchestrator.NoApiKey) as other:
        orchestrator.ask("q")
    assert "rejected" in str(one.value) and "rejected" not in str(other.value)
    assert "ant auth login" in str(other.value) and "ANTHROPIC_AUTH_TOKEN" in str(other.value)


def test_only_a_kind_of_record_that_can_be_described_is_openable():
    from phmsa_kg import config

    assert orchestrator.openable(config.ID + "operator/7") and orchestrator.openable(config.ID + "cfr/49/195.452")
    assert not orchestrator.openable(config.ID + "risk/7-TX-hl-2026-08-31")


def test_a_record_is_read_without_starting_the_tool_server(monkeypatch):
    from test_mcp_server import ReadDriver

    from phmsa_kg import config
    from phmsa_kg.mcp_server.graph_tools import BUILD
    from phmsa_kg.mcp_server.record_tools import describe_query

    iri = config.ID + "operator/7"
    driver = ReadDriver({describe_query("operator"): [{"iri": iri, "name": "ACME PIPELINE CO"}], BUILD: [{"id": "b-test"}]})
    monkeypatch.setattr(orchestrator, "open_tools", lambda: pytest.fail("it started the tool server"))
    monkeypatch.setattr(orchestrator.neo4j.GraphDatabase, "driver", lambda *args, **kwargs: driver)
    item = orchestrator.describe(iri)
    assert item["tool"] == "describe_record" and item["values"]["properties"] == {"name": "ACME PIPELINE CO"}


def test_the_list_names_each_question_once_and_says_which_state_a_brief_is_for(monkeypatch):
    from test_mcp_server import ReadDriver

    from phmsa_kg.mcp_server.graph_tools import BUILD
    from phmsa_kg.mcp_server.memory import LISTED as LISTED_QUERY

    brief = orchestrator.question_for("TX", "hl")
    rows = [{"iri": "3", "question": brief, "setup": "single", "created_at": "2026-12-03"},
            {"iri": "2", "question": "How many?", "setup": "single", "created_at": "2026-12-02"},
            {"iri": "1", "question": brief, "setup": "multi", "created_at": "2026-12-01"}]
    driver = ReadDriver({LISTED_QUERY: rows, BUILD: [{"id": "b-test"}]})
    monkeypatch.setattr(orchestrator.neo4j.GraphDatabase, "driver", lambda *args, **kwargs: driver)
    listed = orchestrator.listed()
    assert [row["iri"] for row in listed] == ["2", "1"]  # the multi-agent brief stands for its question
    assert (listed[1]["state"], listed[1]["system"]) == ("TX", "hl") and "state" not in listed[0]


# --- the words ---

@pytest.mark.parametrize(("text", "expected"), [
    ("a rate of 13.426512345 incidents", "A rate of 13.43 incidents"), ("0.0123456 per mile", "0.012 per mile"),
    ("rule 195.446 applies", "Rule 195.446 applies"), ("sig_count is 6 for hl", "Significant incidents is 6 for hazardous liquid"),
    ("for hazardous liquid (hl) pipe", "For hazardous liquid pipe"), ("over 27844.39 mile-years", "Over 27,844 mile-years"),
    ("operator 31174 of 16369.271234 miles", "Operator 31174 of 16,369 miles"),
    ("the graph shall hold", "The graph shall hold")])
def test_an_agents_sentence_is_made_readable(text, expected):
    assert views.readable(text) == expected


@pytest.mark.parametrize(("given", "expected"), [
    ({"dimension": "decade", "state": "TX", "system": "hl"}, "Worked out incident rates by decade in Texas, hazardous liquid"),
    ({"dimension": "decade", "state": "TEXAS", "system": "gt"}, "Worked out incident rates by decade in Texas, gas transmission"),
    ({"dimension": "decade"}, "Worked out incident rates by decade"), (None, "Worked out incident rates by group")])
def test_a_search_says_what_it_looked_at(given, expected):
    assert views.did("incident_rates", given) == expected


def test_a_model_date_that_is_no_date_is_said_to_be_unknown():
    assert views.long_date("2026-08-31") == "31 August 2026" and views.long_date("soon") == views.long_date(None)
