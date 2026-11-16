"""What the planner app shows: a brief, an answer, an evidence item and a record, as functions over plain data (the
dicts a checked result and its ledger dump to). They hold no orchestrator and no connection: the app passes in the
function that opens a record.

Every rule a brief or an answer cites is an alleged violation, never a finding: the words say so wherever one appears.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import streamlit as st

ALLEGED = ("Every rule cited here is an alleged violation: a citation in an enforcement case, not a finding "
           "that the operator broke it.")
RECORD_ALLEGED = "An alleged violation: the citation as an enforcement case recorded it, not a finding."
SAVERS = {"agent": "saved by the agent", "client": "saved by an MCP client (its ledger is the client's own)"}


def is_brief(result: dict[str, Any]) -> bool:
    return "ranking" in result


def saved_line(row: dict[str, Any]) -> str:
    """One line for a saved investigation: who saved it, when, and the build it was made on."""
    line = (f"{SAVERS.get(str(row.get('saved_by')), 'saved by an MCP client (its ledger is the client\'s own)')}, "
            f"{row.get('created_at', 'unknown time')}, {row.get('setup', '?')} agent, graph build {row.get('build_id')}")
    if row.get("earlier_build"):
        line += ". It was made on an earlier build than the database holds now"
    return line


def _cited(text: str, evidence: list[str]) -> str:
    return f"{text} [{', '.join(evidence)}]"


def render_brief(brief: dict[str, Any]) -> None:
    st.markdown(f"**{brief['question']}**")
    st.caption(f"Risk assessments as of {brief['as_of']}, graph build {brief['build_id']}. {ALLEGED}")
    for unit in brief["ranking"]:
        st.subheader(f"{unit['rank']}. {unit['operator_name']} (operator {unit['operator']})")
        if unit["reasons"]:
            st.markdown("Why this unit:\n\n" + "\n".join(f"- {_cited(r['text'], r['evidence'])}"
                                                         for r in unit["reasons"]))
        if unit["rules_to_check"]:
            st.markdown("Rules to check (alleged violations, not findings):\n\n" + "\n".join(
                f"- {rule['section']}: {_cited(rule['why'], rule['evidence'])}" for rule in unit["rules_to_check"]))
    _tail(brief, "brief")


def render_answer(answer: dict[str, Any]) -> None:
    st.markdown(f"**{answer['question']}**")
    st.caption(f"Facts as of {answer['as_of']}, graph build {answer['build_id']}. {ALLEGED}")
    result = answer["result"]
    shown = ", ".join(result["items"]) if result["items"] else ("none" if result["value"] is None
                                                                else str(result["value"]))
    st.markdown(f"**Result ({result['kind']}):** {shown}")
    if answer["claims"]:
        st.markdown("Why:\n\n" + "\n".join(f"- {_cited(c['text'], c['evidence'])}" for c in answer["claims"]))
    _tail(answer, "answer")


def _tail(result: dict[str, Any], what: str) -> None:
    if result["caveats"]:
        st.markdown("Caveats:\n\n" + "\n".join(f"- {caveat}" for caveat in result["caveats"]))
    if result["removed_claims"]:
        st.warning(f"Removed claims. These failed the citation check and are not part of the {what}:\n\n"
                   + "\n".join(f"- {claim}" for claim in result["removed_claims"]))


def render_record(item: dict[str, Any]) -> None:
    """A record as `describe_record` returned it: the allow-listed properties, or that it isn't there."""
    values = item["values"]
    if not values.get("found"):
        st.caption(f"Record not found in the graph build {item['build_id']}.")
        return
    if values.get("kind") == "violation":
        st.caption(RECORD_ALLEGED)
    st.json(values["properties"])


def render_evidence(ledger: list[dict[str, Any]], describe: Callable[[str], dict[str, Any]], scope: str) -> None:
    """Every evidence item opens to its tool, arguments, build and sources, and each source to its record."""
    st.markdown("Evidence")
    records: dict[str, dict[str, Any]] = st.session_state.setdefault("records", {})
    for item in ledger:
        with st.expander(f"{item['evidence_id']}: {item['tool']}"):
            st.markdown(f"Tool `{item['tool']}`, graph build {item['build_id']}, retrieved {item['retrieved_at']}")
            st.json(item["arguments"])
            st.caption("Values")
            st.json(item["values"])
            for source in item["sources"]:
                if st.button(f"Open {source}", key=f"{scope}|{item['evidence_id']}|{source}"):
                    try:
                        records[source] = describe(source)
                    except Exception as failure:  # noqa: BLE001  shown as a message, never an error page
                        st.warning(f"The record couldn't be opened: {type(failure).__name__}: {failure}")
                if source in records:
                    render_record(records[source])


def render_result(result: dict[str, Any], ledger: list[dict[str, Any]], describe: Callable[[str], dict[str, Any]],
                  scope: str) -> None:
    (render_brief if is_brief(result) else render_answer)(result)
    render_evidence(ledger, describe, scope)
