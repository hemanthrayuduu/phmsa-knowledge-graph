"""The planner app: pick a state for an inspection brief or ask a question, and read the answer with a picture of the
records behind it.

It talks only to the orchestrator, and draws with `phmsa_kg.app.views` and `phmsa_kg.app.picture`. Saved answers open
without an API key; a live question needs one, and says so when there is none. Run it with `phmsa-kg app`
(127.0.0.1:8501 only). With PHMSA_KG_PUBLIC=1 (a hosted copy) nothing is saved, questions are limited, and the
maintainer's options are left out.
"""

from __future__ import annotations

import html
import sys
import time
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import streamlit as st

from phmsa_kg.agents import orchestrator
from phmsa_kg.app import picture, views

AS_OF = date(2026, 8, 31)
REPOSITORY = "https://github.com/hemanthrayuduu/phmsa-knowledge-graph"
PIPELINES = {"hl": "Hazardous liquid", "gt": "Gas transmission"}
SETUPS = {"multi": "multi-agent", "single": "single agent"}
EXAMPLES = ("Which rules has Colonial Pipeline been cited under most?",
            "Which rules are cited most after corrosion incidents?",
            "Which decade of pipe has the most incidents per mile in Texas?")
ANSWER = "answer"  # the part of the page's address that names a live question
FIRST = ("hl", "TX")  # the brief the first page shows, when it is saved
SAVED_SHOWN = 4
OLD_ELEMENTS = 14  # more than the elements the first page has, one under the other

PUBLIC = orchestrator.public()
st.set_page_config(page_title="Pipeline inspection planner", page_icon=str(Path(__file__).parent / "static" / "icon.svg"), layout="wide")
st.html(f"<style>{(Path(__file__).parent / 'page.css').read_text()}</style>")


@st.cache_data(ttl=600, show_spinner=False)
def saved_work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return orchestrator.overview(), orchestrator.listed()


@st.cache_data(ttl=600, max_entries=60, show_spinner=False)
def saved_answer(iri: str) -> dict[str, Any] | None:
    """A saved investigation with its picture, or None."""
    row = orchestrator.opened(iri)
    return None if row is None else {**row, "graph": orchestrator.graph_of(row["result"], row["ledger"])}


def visitor() -> str:
    """The visitor's address: the last one in the header the host's proxy adds, since a visitor can write the rest."""
    passed = st.context.headers.get("X-Forwarded-For", "")
    return passed.split(",")[-1].strip() or str(st.context.ip_address or "unknown")


def show(iri: str) -> None:
    st.session_state["open"] = {"iri": iri}


def start(question: str, title: str = "", setup: str = "multi", as_of: date | None = None, state: str | None = None,
          system: str | None = None) -> None:
    """Begin a live question, and put its ID in the page's address, so that a reload comes back to it."""
    name = orchestrator.begin(question, setup, as_of, state, system, title=title, visitor=visitor())
    st.session_state["open"] = {"job": name}
    st.query_params[ANSWER] = name


def home() -> None:
    gone = st.session_state.pop("open", None) or {}
    if "job" in gone:
        orchestrator.stop(gone["job"])  # one that is done stays as it is
    st.query_params.clear()


def fill(question: str) -> None:
    st.session_state["question"] = question


# --- the first page ---

def left_today() -> Any:
    return orchestrator.left(visitor()) if PUBLIC else None


def allowance_line(left: Any) -> None:
    if left is not None and left.questions:
        st.caption(f"You have {left.questions} live question{'' if left.questions == 1 else 's'} left today.")
    elif left is not None:
        st.caption(left.reason)


def brief_form(overview: dict[str, Any], rows: list[dict[str, Any]], left: Any) -> None:
    system = st.segmented_control("Pipelines", list(PIPELINES), format_func=lambda code: PIPELINES[code], default="hl",
                                  help="Hazardous liquid is crude oil, gasoline, diesel and the like.",
                                  key="system") or "hl"
    ready = {row["state"]: row["iri"] for row in rows if row.get("system") == system}
    open_to_ask = left is None or left.questions > 0
    ranked = overview["states"].get(system, []) if open_to_ask else []
    states = sorted({*ready, *ranked}, key=lambda code: (code not in ready, views.STATES.get(code, code)))
    if not states:
        st.caption("No brief is ready for these pipelines.")
        return
    first = states.index(FIRST[1]) if FIRST[1] in states else 0
    state = st.selectbox("State", states, index=first, key=f"state-{system}", format_func=lambda code: (
        str(views.STATES.get(code, code)) + (" (ready to open)" if code in ready else "")))
    if state in ready:
        st.button("Show the brief", type="primary", on_click=show, args=(ready[state],))
        st.caption("The agents have already done this one, so it opens at once.")
    else:
        st.button("Make the brief", type="primary", on_click=start, args=(orchestrator.question_for(state, system),),
                  kwargs={"title": views.place(state, system), "state": state, "system": system})
        st.caption("The agents work on a new brief for about 2 minutes.")
        allowance_line(left)


def question_form(left: Any) -> None:
    closed = left is not None and not left.questions
    question = st.text_area("Your question", key="question", placeholder=EXAMPLES[0], height=90,
                            max_chars=orchestrator.QUESTION_LENGTH, disabled=closed)
    setup, as_of = "multi", None
    if not PUBLIC:
        with st.expander("Options"):
            setup = st.selectbox("Setup", list(SETUPS), format_func=lambda name: SETUPS[name])
            if st.checkbox("Read the facts as of a date"):
                as_of = st.date_input("As of", value=AS_OF)
    st.button("Ask", type="primary", disabled=closed or not question.strip(), on_click=start,
              kwargs={"question": question.strip(), "setup": setup, "as_of": as_of})
    if closed:
        allowance_line(left)
        return
    st.caption("An answer usually takes under a minute." + (" Incident reports' own words are left out of this copy for "
                                                         "privacy, so ask about figures, companies, cases or rules."
                                                         if PUBLIC else ""))
    allowance_line(left)
    with st.container(gap="xsmall"):
        st.markdown("Or start from one of these:")
        for number, example in enumerate(EXAMPLES):
            st.button(example, key=f"example-{number}", type="tertiary", on_click=fill, args=(example,))


def distinct(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The saved questions that aren't a state's brief, without near repeats of one shown."""
    shown: list[dict[str, Any]] = []
    known = [row["question"].lower() for row in rows if "state" in row]
    for row in rows:
        words = row["question"].lower()
        if "state" not in row and all(SequenceMatcher(None, words, other).ratio() < 0.8 for other in known):
            shown.append(row)
            known.append(words)
    return shown[:SAVED_SHOWN]


def first_page() -> None:
    try:
        overview, rows = saved_work()
    except Exception as failure:  # noqa: BLE001
        st.title("Pipeline inspection planner")
        st.warning(f"The database can't be read: {views.plain(type(failure).__name__)}. "
                   "It may still be starting: reload the page in a minute.")
        return
    left = left_today()
    words, drawing = st.columns([5, 6], gap="large")
    with words:
        st.html('<p class="brand">Pipeline inspection planner</p>')
        st.title("See which US pipelines to inspect first, and why")
        st.html(f'<p class="lead">AI agents search a graph of {overview["incidents"]:,} pipeline incidents, '
                f'{overview["cases"]:,} federal enforcement cases and {overview["rules"]:,} safety rules. Every answer '
                'shows the records behind it.</p>')
        brief, own = st.tabs(["Get a state’s inspection brief", "Ask your own question"])
        with brief:
            brief_form(overview, rows, left)
        with own:
            question_form(left)
    with drawing:
        example = next((row for row in rows if (row.get("system"), row.get("state")) == FIRST), rows[0] if rows else None)
        opened = saved_answer(example["iri"]) if example else None
        if example and opened:
            what = (views.place(example["state"], example["system"]) if "state" in example
                    else views.plain(example["question"]))
            st.markdown(f"**The records behind one answer** ({what})")
            picture.render_graph(opened["graph"], "first")
            st.button("Open this answer", on_click=show, args=(example["iri"],))
    st.divider()
    st.html("""<ol class="steps">
<li><b>You ask</b>Pick a state for a ready inspection brief, or type a question in plain English.</li>
<li><b>Agents search</b>One agent plans the work. Others look up incidents, companies, cases and rules in the graph.</li>
<li><b>Code checks</b>Each claim is compared with the records it cites. A claim that doesn’t match is removed.</li></ol>""")
    more = distinct(rows)
    if more:
        st.subheader("More answers to open")
        with st.container(gap="xsmall"):
            for number, row in enumerate(more):
                st.button(views.plain(row["question"]), key=f"saved-{number}", type="tertiary", on_click=show,
                          args=(row["iri"],))
    if not PUBLIC:
        maintainer()
    foot()


def maintainer() -> None:
    """What only a copy on the maintainer's machine shows: the spend, and a search by operator."""
    with st.expander("Saved investigations of one operator"):
        operator = st.number_input("Operator ID", min_value=1, step=1, value=1)
        if st.button("Recall saved investigations"):
            try:
                st.session_state["recalled"] = orchestrator.recall(int(operator))
            except Exception as failure:  # noqa: BLE001
                st.warning(f"The saved investigations couldn't be read: {views.plain(type(failure).__name__)}: "
                           f"{views.plain(failure)}")
        found = st.session_state.get("recalled")
        if found is not None and not found:
            st.info("No saved investigations for this operator.")
        for number, row in enumerate(found or []):
            st.markdown(f"**{views.plain(row.get('question', ''))}**")
            st.caption(views.saved_line(row))
            st.button("Open", key=f"recalled-{number}", on_click=lambda row=row: st.session_state.update(
                open={"row": row}))
    st.caption(f"Logged spend \\${orchestrator.spent():.2f}. Live questions stop at \\${orchestrator.STOP_AT:.0f} "
               "(the LLM budget is \\$30).")


def foot() -> None:
    st.divider()
    st.html('<p class="foot">An independent project, not a service of the US government. The data is public: incident and '
            'enforcement records of the Pipeline and Hazardous Materials Safety Administration (PHMSA) up to 31 August '
            '2026, and the federal rules from eCFR.gov. A ranking is a model’s estimate, and a cited rule is an alleged '
            'violation, not a finding.'
            + (' Questions are answered by Claude, Anthropic’s AI model. This site keeps a new answer for an hour at '
               'most. To limit questions, it counts them by a scrambled form of your internet address.' if PUBLIC else '')
            + '<br>Built with Neo4j, an RDF rules graph, MCP tools and Claude agents. '
            f'<a href="{html.escape(REPOSITORY)}">Code, data and tests on GitHub</a></p>')


# --- a live question ---

def work(name: str, job: orchestrator.Job) -> None:
    """Show what the agents do as they do it, and then the answer. A failure says why, with a way back."""
    st.button("Start over", icon=":material/arrow_back:", on_click=home)
    st.title(views.plain(job.title))
    status = st.status("One agent is planning the search", expanded=True)
    clock = status.empty()
    for _ in range(OLD_ELEMENTS):  # Streamlit keeps the last page, greyed, under a page that is still running
        st.empty()
    shown = 0
    while True:
        done = job.done.wait(1)
        clock.caption(f"{time.monotonic() - job.began:.0f} seconds so far. An answer usually takes under a minute, and a "
                      "state’s brief about two. You can leave this page open and come back to it.")
        for what, detail in job.steps[shown:]:
            shown += 1
            if what == "plan":
                count = len(detail.steps)
                status.update(label="The agents are searching the graph", expanded=True)
                status.markdown(f"Planned the search in {count} step{'' if count == 1 else 's'}")
            elif what == "evidence":
                status.markdown(views.plain(views.did(detail.tool, detail.arguments)))
            elif what == "write":
                status.update(label="Writing the answer and checking every claim", expanded=True)
        if done:
            break
    if job.failure is None:
        st.session_state["open"] = {"job": name, "row": {**job.answer, "live": True}}
        st.rerun()
    status.update(label="Stopped", state="error", expanded=False)
    st.warning(why(job.failure))


def why(failure: BaseException) -> str:
    """What went wrong with a live question, for the visitor. A public copy names nothing of the machine it runs on."""
    if isinstance(failure, orchestrator.LimitReached | orchestrator.LiveQuestionsOff):
        return str(failure)
    if isinstance(failure, orchestrator.Stopped):
        return "This question was given up before it was answered."
    if not PUBLIC:
        said = views.plain(failure)
        if isinstance(failure, orchestrator.NoApiKey):
            return said
        return (f"Stopped at the spend limit: {said}" if isinstance(failure, orchestrator.BudgetExceeded) else
                f"The investigation didn't finish: {views.plain(type(failure).__name__)}: {said}")
    if isinstance(failure, orchestrator.NoApiKey):
        return "Live questions aren't working right now. The ready-made answers are open."
    if isinstance(failure, orchestrator.BudgetExceeded):
        return "This question needed more work than one question may use, so it was stopped. Try a narrower one."
    print(f"A question failed: {type(failure).__name__}", file=sys.stderr)
    return ("The agents couldn't finish this one. It doesn't count as one of your questions: try again, or ask it "
            "another way.")


# --- an answer ---

def answer_page(row: dict[str, Any]) -> None:
    st.button("Start over", icon=":material/arrow_back:", on_click=home)
    try:
        result, ledger = row["result"], row.get("ledger") or []
        graph = row.get("graph") or orchestrator.graph_of(result, ledger)
        brief = views.is_brief(result)
        place = views.brief_place(ledger) if brief else None
        st.title(views.plain(f"{place}: inspect these first" if place else row.get("question", "")))
        st.caption(answer_line(row))
        views.render_ai_mark(by_claude=bool(row.get("live")) or row.get("saved_by") == "agent")
        found, drawing = st.columns([5, 7], gap="large")
        with found:
            if brief:
                views.render_units(result, graph)
            else:
                views.render_result(result, graph)
        with drawing:
            picture.render_graph(graph, "answer")
        why, evidence, limits = st.tabs([
            "Why", f"Evidence ({len(ledger)} {'search' if len(ledger) == 1 else 'searches'})", "Limits and removed claims"])
        with why:
            views.render_reasons(result)
        with evidence:
            views.render_evidence(ledger, orchestrator.describe, str(row.get("iri", "live")), orchestrator.openable)
        with limits:
            views.render_limits(result)
    except Exception:  # noqa: BLE001  a client can save anything
        st.warning("This saved investigation can't be displayed: it is missing parts the page needs.")
    foot()


def answer_line(row: dict[str, Any]) -> str:
    facts = f"Facts as of {views.long_date(row['result'].get('as_of'))}"
    if row.get("live"):
        return f"{facts}. Answered just now in {row['seconds']:.0f} seconds, for {row['cost'] * 100:.1f} cents of AI use."
    return f"{facts}. Answered on {views.long_date(row.get('created_at'))}." if PUBLIC else f"{facts}. {views.saved_line(row)}"


opened = st.session_state.get("open") or {}
asked = st.query_params.get(ANSWER)
if asked and not opened:  # a reload, or a connection that dropped: the question went on without the page
    opened = {"job": asked}
    st.session_state["open"] = opened
if "row" in opened:
    answer_page(opened["row"])
elif "job" in opened:
    job = orchestrator.follow(opened["job"])
    if job is None:
        home()
        st.info("That answer isn't kept any more. A live answer stays for up to an hour.")
        first_page()
    else:
        work(opened["job"], job)
elif "iri" in opened:
    row = saved_answer(opened["iri"])
    if row is None:
        home()
        st.rerun()
    answer_page(row)
else:
    first_page()
