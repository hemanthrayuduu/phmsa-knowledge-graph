"""The planner app, driven by Streamlit's AppTest over a stand-in orchestrator. No test calls the API or a database;
every sentence here is made up."""

import ast
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from phmsa_kg import cli
from phmsa_kg.agents import orchestrator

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


def recalled(app):
    app.number_input[0].set_value(7).run()
    next(button for button in app.button if "Recall" in button.label).click().run()
    return app


def shown(app) -> str:
    parts = [element.value for element in app.markdown] + [element.value for element in app.caption]
    parts += [element.value for element in app.warning] + [element.value for element in app.info]
    parts += [element.value for element in app.subheader] + [element.value for element in app.header]
    return "\n".join(str(part) for part in parts)


def test_a_saved_brief_renders_with_its_evidence(app):
    assert not app.exception
    recalled(app)
    assert not app.exception
    text = shown(app)
    assert "ACME PIPELINE CO" in text and "A made-up reason with 2.41 incidents." in text
    assert "A made-up caveat." in text and "a made-up claim that failed" in text
    labels = [expander.label for expander in app.expander]
    assert any(label.startswith("E1") and "rank_operators" in label for label in labels)
    assert any(label.startswith("E2") and "cited_sections" in label for label in labels)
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
    opener = next(button for button in app.button if button.label.startswith("Open") and CASE in button.label)
    opener.click().run()
    assert asked == [CASE] and not app.exception
    assert "195.452(c)" in str([element.value for element in app.json])
    assert any("alleged" in str(element.value).lower() for element in [*app.caption, *app.warning])  # a violation record


def test_a_missing_record_says_so(monkeypatch, app):
    monkeypatch.setattr(orchestrator, "describe", lambda iri: {**RECORD, "values": {"found": False, "kind": "violation"}})
    recalled(app)
    next(button for button in app.button if CASE in button.label).click().run()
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
    assert not re.search(r"\bviolated\b|\bproven\b", text, re.IGNORECASE)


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
