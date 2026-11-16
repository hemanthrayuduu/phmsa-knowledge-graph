"""The planner app: ask a question, read the ranked brief or the answer, and open every cited record.

It talks only to the orchestrator, and draws with `phmsa_kg.app.views`. Saved investigations and their evidence read
without an API key; a live question needs one, and says so when there is none. Run it with `phmsa-kg app`
(127.0.0.1:8501 only).
"""

from __future__ import annotations

from datetime import date

import streamlit as st

from phmsa_kg.agents import orchestrator
from phmsa_kg.app import views

AS_OF = date(2026, 8, 31)
SYSTEMS = {"hazardous liquid": "hl", "gas transmission": "gt"}

st.set_page_config(page_title="Pipeline inspection planner", layout="wide")
st.title("Pipeline inspection planner")
st.caption("Briefs and answers come with an evidence ledger. Every rule cited is an alleged violation, not a finding.")
st.metric("Logged spend", f"${orchestrator.spent():.2f}")
st.caption(f"Live questions stop at ${orchestrator.STOP_AT:.0f} of logged spend (the LLM budget is $30).")

ask_tab, saved_tab = st.tabs(["Ask", "Saved investigations"])

with ask_tab:
    question = st.text_area("Question", placeholder="Which units in Texas should be inspected first?")
    setup = st.selectbox("Setup", ["multi", "single"], format_func=lambda s: {"multi": "multi-agent",
                                                                             "single": "single agent"}[s])
    left, right = st.columns(2)
    state = left.text_input("State for a brief (leave empty to answer the question as asked)", max_chars=2)
    system = right.selectbox("System for a brief", list(SYSTEMS))
    use_date = st.checkbox("Read the facts as of a date")
    as_of = st.date_input("As of", value=AS_OF, disabled=not use_date)
    if st.button("Ask"):
        try:
            with st.spinner("Investigating"):
                st.session_state["asked"] = orchestrator.ask(
                    question, setup, as_of if use_date else None,
                    state.strip().upper() or None, SYSTEMS[system] if state.strip() else None)
        except orchestrator.NoApiKey as failure:
            st.warning(str(failure))
        except orchestrator.BudgetExceeded as failure:
            st.warning(f"Stopped at the spend limit: {failure}")
        except orchestrator.AgentFailed as failure:
            st.warning(str(failure))
        except Exception as failure:  # noqa: BLE001  the page shows a message, never a stack trace
            st.warning(f"The investigation didn't finish: {type(failure).__name__}: {failure}")
    asked = st.session_state.get("asked")
    if asked:
        views.render_result(asked["result"], asked["ledger"], orchestrator.describe, "asked")

with saved_tab:
    st.caption("Read from the database, with no API key.")
    operator = st.number_input("Operator ID", min_value=1, step=1, value=1)
    if st.button("Recall saved investigations"):
        try:
            st.session_state["recalled"] = orchestrator.recall(int(operator))
        except Exception as failure:  # noqa: BLE001
            st.warning(f"The saved investigations couldn't be read: {type(failure).__name__}: {failure}")
    found = st.session_state.get("recalled")
    if found is not None and not found:
        st.info("No saved investigations for this operator.")
    for row in found or []:
        st.markdown(f"### {row['question']}")
        st.caption(views.saved_line(row))
        views.render_result(row["result"], row["ledger"], orchestrator.describe, row["iri"])
