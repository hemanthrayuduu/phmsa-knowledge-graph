"""The planner app, driven by Streamlit's AppTest over a stand-in orchestrator. No test calls the API or a database;
every sentence here is made up."""

import ast
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from phmsa_kg import cli
from phmsa_kg.agents import orchestrator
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


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(orchestrator, "spent", lambda: 1.25)
    monkeypatch.setattr(orchestrator, "recall", lambda operator_id, k=5: [saved()])
    monkeypatch.setattr(orchestrator, "describe", lambda iri: RECORD)
    return AppTest.from_file(str(PLANNER), default_timeout=30).run()


PROVEN = r"\bviolated\b|\bproven\b|in violation|non-?compliant"
INJECT = "![x](http://example.invalid/?q=1) and [link](http://example.invalid) and http://example.invalid/auto"


def live_markdown(text: str) -> list[str]:
    """What a markdown renderer would turn into an image, a link or an autolink (a backslash defuses each)."""
    return re.findall(r"(?<!\\)!\[|(?<!\\)\[[^\]]*\]\(|(?<!\\)https?:", text)


def recalled(app):
    app.number_input[0].set_value(7).run()
    next(button for button in app.button if "Recall" in button.label).click().run()
    return app


def shown(app) -> str:
    parts = [element.value for element in app.markdown] + [element.value for element in app.caption]
    parts += [element.value for element in app.warning] + [element.value for element in app.info]
    parts += [element.value for element in app.subheader] + [element.value for element in app.header]
    parts += [str(element.value) for element in app.json] + [expander.label for expander in app.expander]
    parts += [button.label for button in app.button]
    return "\n".join(str(part) for part in parts)


def test_a_saved_brief_renders_with_its_evidence(app):
    assert not app.exception
    recalled(app)
    assert not app.exception
    text = shown(app)
    assert "ACME PIPELINE CO" in text and "A made-up reason with 2.41 incidents." in text
    assert "A made-up caveat." in text and "a made-up claim that failed" in text
    labels = [expander.label for expander in app.expander]
    assert any(label.startswith("E1") and views.plain("rank_operators") in label for label in labels)
    assert any(label.startswith("E2") and views.plain("cited_sections") in label for label in labels)
    assert "$1.25" in str([metric.value for metric in app.metric]) and "$25" in shown(app)  # the spend and the stop
    assert "saved by the agent" in text and "b-test" in text


def test_a_client_save_is_marked_and_an_earlier_build_is_said(monkeypatch, app):
    monkeypatch.setattr(orchestrator, "recall", lambda operator_id, k=5: [saved(ANSWER, "client", earlier=True)])
    recalled(app)
    text = shown(app)
    assert "saved by an MCP client" in text and "earlier build" in text and "A made-up fact." in text


def test_a_source_opens_its_record(monkeypatch, app):
    asked = []
    monkeypatch.setattr(orchestrator, "describe", lambda iri: asked.append(iri) or RECORD)
    recalled(app)
    assert not asked  # nothing is opened until it is asked for
    opener = next(button for button in app.button if button.label.startswith("Open") and views.plain(CASE) in button.label)
    opener.click().run()
    assert asked == [CASE] and not app.exception
    assert "195.452(c)" in str([element.value for element in app.json])
    assert any("alleged" in str(element.value).lower() for element in [*app.caption, *app.warning])  # a violation record


def test_a_missing_record_says_so(monkeypatch, app):
    monkeypatch.setattr(orchestrator, "describe", lambda iri: {**RECORD, "values": {"found": False, "kind": "violation"}})
    recalled(app)
    next(button for button in app.button if views.plain(CASE) in button.label).click().run()
    assert "not found" in shown(app).lower()


def test_the_spend_stop_shows_as_a_message(monkeypatch, app):
    def refuse(*args, **kwargs):
        raise orchestrator.BudgetExceeded("The next call would reach the $25 stop.")

    monkeypatch.setattr(orchestrator, "ask", refuse)
    app.text_area[0].set_value("Which units first?").run()
    next(button for button in app.button if button.label == "Ask").click().run()
    assert not app.exception and not app.error
    assert any("$25 stop" in warning.value for warning in app.warning)


def test_asking_without_a_key_says_so(monkeypatch, app):
    def refuse(*args, **kwargs):
        raise orchestrator.NoApiKey("No API key.")

    monkeypatch.setattr(orchestrator, "ask", refuse)
    app.text_area[0].set_value("How many?").run()
    next(button for button in app.button if button.label == "Ask").click().run()
    assert not app.exception and any("API key" in warning.value for warning in app.warning)


def test_a_live_answer_renders(monkeypatch, app):
    calls = []
    monkeypatch.setattr(orchestrator, "ask", lambda *args, **kwargs: calls.append((args, kwargs)) or
                        {"kind": "answer", "result": ANSWER, "ledger": LEDGER})
    app.text_area[0].set_value("How many?").run()
    next(button for button in app.button if button.label == "Ask").click().run()
    assert calls and not app.exception and "A made-up fact." in shown(app)


def test_rules_to_check_are_labeled_alleged(app):
    recalled(app)
    text = shown(app)
    assert re.search(r"rules to check.*alleged", text, re.IGNORECASE | re.DOTALL)
    assert "alleged violation" in text.lower()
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
                                                                       "phmsa_kg.app.views"}
    assert not {name for name in planner if name.split(".")[0] in ("anthropic", "neo4j", "mcp")}
    assert not {name for name in imports_of(PLANNER.parent / "views.py") if name.startswith("phmsa_kg")}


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


def injected():
    brief = {**BRIEF, "question": INJECT, "caveats": [INJECT], "removed_claims": [INJECT],
             "ranking": [{"rank": 1, "operator": "7", "operator_name": INJECT,
                          "reasons": [{"text": INJECT, "evidence": ["E1"]}],
                          "rules_to_check": [{"section": INJECT, "why": INJECT, "evidence": ["E2"]}]}]}
    answer = {**ANSWER, "question": INJECT, "caveats": [INJECT], "removed_claims": [INJECT],
              "claims": [{"text": INJECT, "evidence": ["E1"]}],
              "result": {"kind": "list", "items": [INJECT], "value": None}}
    return [saved(brief), saved(answer, "client", iri="https://example.org/id/investigation/test-2")]


def test_model_client_and_record_text_never_renders_as_markdown(monkeypatch, app):
    monkeypatch.setattr(orchestrator, "recall", lambda operator_id, k=5: injected())
    monkeypatch.setattr(orchestrator, "describe", lambda iri: {**RECORD, "values": {
        "found": True, "kind": "case", "properties": {"note": INJECT}}})
    recalled(app)
    next(button for button in app.button if views.plain(CASE) in button.label).click().run()
    assert not app.exception
    markdown = [str(element.value) for element in [*app.markdown, *app.caption, *app.warning, *app.info,
                                                   *app.subheader, *app.header]]
    markdown += [expander.label for expander in app.expander] + [button.label for button in app.button]
    assert any("example.invalid" in value for value in markdown)  # the text is shown ...
    assert not [hit for value in markdown for hit in live_markdown(value)]  # ... but never as an image or link


def test_a_malformed_client_save_does_not_take_the_tab_down(monkeypatch, app):
    broken = [{**saved(BRIEF, "client", iri="https://example.org/id/investigation/bad-1"), "result": None},
              {"iri": "https://example.org/id/investigation/bad-2", "question": "Broken?", "saved_by": "client",
               "result": {"ranking": [{"rank": 1}]}, "ledger": [{"tool": "x"}]},
              {**saved(ANSWER, "client", iri="https://example.org/id/investigation/bad-3"),
               "result": {"question": "No result key", "claims": None}},
              saved()]
    monkeypatch.setattr(orchestrator, "recall", lambda operator_id, k=5: broken)
    recalled(app)
    assert not app.exception
    text = shown(app)
    assert "can't be displayed" in text and "A made-up reason with 2.41 incidents." in text  # the good row survives


def test_no_view_shows_a_violation_as_proven(monkeypatch, app):
    rows = [saved(BRIEF), saved(ANSWER, "client", iri="https://example.org/id/investigation/test-2")]
    monkeypatch.setattr(orchestrator, "recall", lambda operator_id, k=5: rows)
    monkeypatch.setattr(orchestrator, "describe", lambda iri: {**RECORD, "values": {
        "found": True, "kind": "case", "properties": {"citation": "195.452(c)"}}})
    recalled(app)
    for opener in [button for button in app.button if button.label.startswith("Open")][:2]:
        opener.click().run()
    text = shown(app)
    assert "195.452(c)" in text and not re.search(PROVEN, text, re.IGNORECASE)
    assert any("alleged" in str(element.value).lower() for element in [*app.caption, *app.warning])


@pytest.mark.parametrize("kind", ["case", "violation"])
def test_a_case_or_violation_record_is_labeled_alleged(monkeypatch, app, kind):
    monkeypatch.setattr(orchestrator, "describe", lambda iri: {**RECORD, "values": {
        "found": True, "kind": kind, "properties": {"citation": "x"}}})
    recalled(app)
    next(button for button in app.button if views.plain(CASE) in button.label).click().run()
    assert any("alleged" in str(element.value).lower() for element in app.caption)


def test_a_repeated_source_does_not_clash_on_its_button_key(monkeypatch, app):
    twice = [{**LEDGER[1], "sources": [CASE, CASE]}]
    monkeypatch.setattr(orchestrator, "recall", lambda operator_id, k=5: [{**saved(), "ledger": twice}])
    recalled(app)
    assert not app.exception


def test_the_record_cache_is_keyed_by_build_and_iri(monkeypatch, app):
    two_builds = [{**LEDGER[1], "build_id": "b-1", "sources": [CASE]},
                  {**LEDGER[1], "evidence_id": "E3", "build_id": "b-2", "sources": [CASE]}]
    monkeypatch.setattr(orchestrator, "recall", lambda operator_id, k=5: [{**saved(), "ledger": two_builds}])
    recalled(app)
    for opener in [button for button in app.button if views.plain(CASE) in button.label]:
        opener.click().run()
    assert sorted(app.session_state["records"]) == [f"b-1|{CASE}", f"b-2|{CASE}"]


def test_a_state_must_be_two_capital_letters_and_needs_a_system(monkeypatch, app):
    calls = []
    monkeypatch.setattr(orchestrator, "ask", lambda *args, **kwargs: calls.append(args) or
                        {"kind": "answer", "result": ANSWER, "ledger": LEDGER})
    app.text_input[0].set_value("T1").run()
    next(button for button in app.button if button.label == "Ask").click().run()
    assert not calls and any("two letters" in warning.value for warning in app.warning)
    app.text_input[0].set_value("tx").run()
    next(button for button in app.button if button.label == "Ask").click().run()
    assert not calls and any("system" in warning.value for warning in app.warning)
    app.selectbox[1].select("gas transmission").run()
    next(button for button in app.button if button.label == "Ask").click().run()
    assert calls and calls[0][3:] == ("TX", "gt")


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
