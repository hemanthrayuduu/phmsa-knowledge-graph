"""What the planner app shows: a brief, an answer, an evidence item and a record, as functions over plain data (the
dicts a checked result and its ledger dump to). They hold no orchestrator and no connection: the app passes in the
function that opens a record.

Every rule a brief or an answer cites is an alleged violation, never a finding: the words say so wherever one appears.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import streamlit as st

ALLEGED = ("Every rule cited here is an alleged violation: a citation in an enforcement case, not a finding "
           "that the operator broke it.")
RECORD_ALLEGED = "An alleged violation: the citation as an enforcement case recorded it, not a finding."
SAVERS = {"agent": "saved by the agent", "client": "saved by an MCP client (its ledger is the client's own)"}


_SPECIAL = re.compile(r"([\\`*_\[\]()<>!#|$~:@&])")
ALLEGED_KINDS = ("violation", "case")


def plain(text: Any) -> str:
    """Untrusted text (the model's, a client's, a record's) made safe for markdown: one line, every markdown
    character backslash-escaped, so an image, a link or a bare URL shows as the text it is and fetches nothing."""
    return _SPECIAL.sub(r"\\\1", " ".join(str(text).split()))


def is_brief(result: Any) -> bool:
    return isinstance(result, dict) and "ranking" in result


def saved_line(row: dict[str, Any]) -> str:
    """One line for a saved investigation: who saved it, when, and the build it was made on."""
    who = SAVERS.get(str(row.get("saved_by")), SAVERS["client"])
    line = (f"{who}, {plain(row.get('created_at', 'unknown time'))}, {plain(row.get('setup', '?'))} agent, "
            f"graph build {plain(row.get('build_id', '?'))}")
    if row.get("earlier_build"):
        line += ". It was made on an earlier build than the database holds now"
    return line


def _cited(text: Any, evidence: Any) -> str:
    return f"{plain(text)} \\[{plain(', '.join(map(str, evidence or [])))}\\]"


def _heading(result: dict[str, Any], lead: str) -> None:
    st.markdown(f"**{plain(result.get('question', ''))}**")
    st.caption(f"{lead} {plain(result.get('as_of', '?'))}, graph build {plain(result.get('build_id', '?'))}. {ALLEGED}")


def render_brief(brief: dict[str, Any]) -> None:
    _heading(brief, "Risk assessments as of")
    for unit in brief.get("ranking") or []:
        st.subheader(f"{plain(unit.get('rank', '?'))}\\. {plain(unit.get('operator_name', '?'))} "
                     f"(operator {plain(unit.get('operator', '?'))})")
        if unit.get("reasons"):
            st.markdown("Why this unit:\n\n" + "\n".join(f"- {_cited(r.get('text', ''), r.get('evidence'))}"
                                                           for r in unit["reasons"]))
        if unit.get("rules_to_check"):
            st.markdown("Rules to check (alleged violations, not findings):\n\n" + "\n".join(
                f"- {plain(rule.get('section', '?'))}: {_cited(rule.get('why', ''), rule.get('evidence'))}"
                for rule in unit["rules_to_check"]))
    _tail(brief, "brief")


def render_answer(answer: dict[str, Any]) -> None:
    _heading(answer, "Facts as of")
    result = answer.get("result") or {}
    items = result.get("items") or []
    value = result.get("value")
    shown = ", ".join(plain(item) for item in items) if items else ("none" if value is None else plain(value))
    st.markdown(f"**Result ({plain(result.get('kind', '?'))}):** {shown}")
    if answer.get("claims"):
        st.markdown("Why:\n\n" + "\n".join(f"- {_cited(c.get('text', ''), c.get('evidence'))}"
                                             for c in answer["claims"]))
    _tail(answer, "answer")


def _tail(result: dict[str, Any], what: str) -> None:
    if result.get("caveats"):
        st.markdown("Caveats:\n\n" + "\n".join(f"- {plain(caveat)}" for caveat in result["caveats"]))
    if result.get("removed_claims"):
        st.warning(f"Removed claims. These failed the citation check and are not part of the {what}:\n\n"
                   + "\n".join(f"- {plain(claim)}" for claim in result["removed_claims"]))


def render_record(item: dict[str, Any]) -> None:
    """A record as `describe_record` returned it: the allow-listed properties, or that it isn't there."""
    values = item.get("values") or {}
    if not values.get("found"):
        st.caption(f"Record not found in the graph build {plain(item.get('build_id', '?'))}.")
        return
    if values.get("kind") in ALLEGED_KINDS:
        st.caption(RECORD_ALLEGED)
    st.json(values.get("properties") or {})


def render_evidence(ledger: list[dict[str, Any]], describe: Callable[[str], dict[str, Any]], scope: str) -> None:
    """Every evidence item opens to its tool, arguments, build and sources, and each source to its record."""
    st.markdown("Evidence")
    records: dict[str, dict[str, Any]] = st.session_state.setdefault("records", {})
    for number, item in enumerate(ledger or []):
        tool = item.get("tool", "?")
        with st.expander(f"{plain(item.get('evidence_id', '?'))}: {plain(tool)}"):
            st.markdown(f"Tool {plain(tool)}, graph build {plain(item.get('build_id', '?'))}, "
                        f"retrieved {plain(item.get('retrieved_at', '?'))}")
            st.json(item.get("arguments") or {})
            st.caption("Values")
            st.json(item.get("values") or {})
            for index, source in enumerate(item.get("sources") or []):
                cache = f"{item.get('build_id', '?')}|{source}"
                if st.button(f"Open {plain(source)}", key=f"{scope}|{number}|{index}|{source}"):
                    try:
                        records[cache] = describe(source)
                    except Exception as failure:  # noqa: BLE001  shown as a message, never an error page
                        st.warning(f"The record couldn't be opened: {plain(type(failure).__name__)}: {plain(failure)}")
                if cache in records:
                    render_record(records[cache])


def render_result(result: dict[str, Any], ledger: list[dict[str, Any]], describe: Callable[[str], dict[str, Any]],
                  scope: str) -> None:
    (render_brief if is_brief(result) else render_answer)(result)
    render_evidence(ledger, describe, scope)


def render_saved(row: dict[str, Any], describe: Callable[[str], dict[str, Any]]) -> None:
    """One saved investigation. A client can save anything, so a row that can't be drawn says so and nothing more."""
    try:
        st.subheader(plain(row.get("question", "")))
        st.caption(saved_line(row))
        render_result(row.get("result"), row.get("ledger") or [], describe, str(row.get("iri", "?")))  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001
        st.warning("This saved investigation can't be displayed: it is missing parts the page needs.")
