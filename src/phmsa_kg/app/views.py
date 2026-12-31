"""What the planner app shows: a brief, an answer, an evidence item and a record, as functions over plain data (the
dicts a checked result, its ledger and its graph dump to). They hold no orchestrator and no connection: the app passes
in the function that opens a record.

Every rule a brief or an answer cites is an alleged violation, never a finding: the words say so wherever one appears.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable
from datetime import date
from typing import Any

import streamlit as st

ALLEGED = "Rules come from enforcement cases. Each is an alleged violation, not a finding that the operator broke it."
RECORD_ALLEGED = "An alleged violation: the citation as an enforcement case recorded it, not a finding."
AI_SOURCE = "https://schema.org/TrainedAlgorithmicMediaDigitalSource"  # made by a trained model; IPTC's term too
SAVERS = {"agent": "saved by the agent", "client": "saved by an MCP client (its ledger is the client's own)"}
SYSTEMS = {"hl": "hazardous liquid", "gt": "gas transmission"}
STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky",
    "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota",
    "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "PR": "Puerto Rico", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
TRY = "Try asking about incident figures, companies, enforcement cases or federal rules."
ITEMS_SHOWN, RULES_SHOWN, SENTENCES_SHOWN = 10, 3, 5
SIGNIFICANT = ("An incident is significant when someone died or went to hospital, or when its cost, spill or fire passed "
               "the federal limits.")

_SPECIAL = re.compile(r"([\\`*_\[\]()<>!#|$~:@&])")
ALLEGED_KINDS = ("violation", "case")
_LONG_NUMBER = re.compile(r"(?<![\w.])\d+\.\d{5,}(?![\w.]*\d)")
# The graph's own names for its figures, as the agents copy them, in plain words. A longer name comes first.
_TERMS = {"shrunk_incident_rate": "incident rate", "shrunk_sig_rate": "significant-incident rate",
          "shrunk_enforcement_rate": "enforcement rate", "enforcement_rate": "enforcement rate",
          "incident_rate": "incident rate", "sig_rate": "significant-incident rate", "sig_count": "significant incidents",
          "system hl": "hazardous liquid", "system gt": "gas transmission", "hl": "hazardous liquid",
          "gt": "gas transmission", "ledger": "evidence"}
_TERM = re.compile(r"\b(" + "|".join(_TERMS) + r")\b", re.IGNORECASE)
_LARGE = re.compile(r"(?<![\w.,])\d{4,}\.\d+(?![\w.]*\d)")
_TWICE = re.compile(r"\b(" + "|".join(dict.fromkeys(_TERMS.values())) + r") \(\1\)", re.IGNORECASE)


def plain(text: Any) -> str:
    """Untrusted text (the model's, a client's, a record's) made safe for markdown: one line, every markdown
    character backslash-escaped, so an image, a link or a bare URL shows as the text it is and fetches nothing."""
    return _SPECIAL.sub(r"\\\1", " ".join(str(text).split()))


def readable(text: Any) -> str:
    """An agent's sentence for reading: a number with five decimals or more is rounded to two, one of a thousand or
    more with decimals to none, and the graph's names for its figures become words. A section number (195.446) and an
    ID stay as they are. The evidence keeps the agent's own figures."""
    whole = _LARGE.sub(lambda found: f"{float(found[0]):,.0f}", str(text))
    rounded = _LONG_NUMBER.sub(lambda found: f"{float(found[0]):.2f}" if float(found[0]) >= 0.1
                               else f"{float(found[0]):.2g}", whole)
    words = _TWICE.sub(r"\1", _TERM.sub(lambda found: _TERMS[found[0].lower()], rounded))
    return words[:1].upper() + words[1:]


def long_date(day: Any) -> str:
    try:
        parsed = date.fromisoformat(str(day)[:10])
    except ValueError:
        return "an unknown date"
    return f"{parsed.day} {parsed:%B %Y}"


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


def render_ai_mark(by_claude: bool) -> None:
    """Say that AI wrote the answer: in words for the visitor, and as schema.org's term for a program. The mark is fixed
    text with nothing of the answer in it, so it is the one place where the page lets a script element through."""
    facts = {"@context": "https://schema.org", "@type": "CreativeWork", "digitalSourceType": AI_SOURCE}
    if by_claude:
        facts["creditText"] = "Written by Claude, Anthropic's AI model"
    st.html(f'<p class="ai-mark" data-digital-source-type="{AI_SOURCE}">Written by AI'
            f'{" (Claude, from Anthropic)" if by_claude else ""}. It can be wrong: check the records it cites, and don’t '
            f'base a safety decision on it.</p><script type="application/ld+json">{json.dumps(facts)}</script>',
            unsafe_allow_javascript=True)


def place(state: str, system: str) -> str:
    return f"{STATES.get(state, state)}, {SYSTEMS.get(system, system)}"


def brief_place(ledger: list[dict[str, Any]]) -> str | None:
    """The state and system a brief is for, from the ranking in its evidence."""
    given = next((item.get("arguments") or {} for item in ledger if item.get("tool") == "rank_operators"), {})
    state, system = str(given.get("state", "")).upper(), str(given.get("system", "")).lower()
    return place(state, system) if state in STATES and system in SYSTEMS else None


# --- what the agents do, in words ---

def did(tool: Any, arguments: Any) -> str:
    """What a tool call did, for the progress list and the evidence. Its arguments are a model's words: escape it."""
    given = arguments if isinstance(arguments, dict) else {}
    state = STATES.get(str(given.get("state") or "").upper(), str(given.get("state") or "").title())
    where = (f" in {state}" if state else "") + (
        f", {SYSTEMS[given['system']]}" if given.get("system") in ("hl", "gt") else "")
    operator = f"operator {given.get('operator_id', '?')}"
    done = {
        "rank_operators": f"Ranked the pipeline operators{where}",
        "explain_score": f"Checked what is behind the risk score of {operator}",
        "operator_profile": f"Read the incidents of {operator}{where}",
        "enforcement_history": f"Read the enforcement cases against {operator}",
        "incident_rates": f"Worked out incident rates by {given.get('dimension', 'group')}{where}",
        "incident_counts": f"Counted incidents by {given.get('field', 'group')}{where}",
        "operator_communities": "Read the groups of operators with similar incidents",
        "operator_community": f"Found the group {operator} belongs to",
        "similar_operators": f"Found the operators most like {operator}",
        "cited_sections": f"Counted the rules cited after incidents of {str(given.get('cause_category', '?')).lower()}",
        "find_operator": f"Looked up the company “{given.get('name', '?')}”",
        "sections_for_topic": f"Searched the rules for “{given.get('topic', '?')}”",
        "follow_references": f"Followed the references of rule {given.get('section', '?')}",
        "section_text": f"Read rule {given.get('section', '?')}",
        "check_significance": f"Checked whether incident {given.get('incident', '?')} is significant",
        "narrative_evidence": f"Read the report of incident {given.get('incident', '?')}",
        "search_narratives": f"Searched the incident reports for “{given.get('text', '?')}”",
        "describe_record": "Opened a record", "sparql": "Queried the rules graph",
        "cypher": "Queried the incident graph", "recall_investigations": f"Recalled earlier work on {operator}",
    }
    return done.get(str(tool), f"Used the tool {tool}")


# --- the answer ---

def _node(graph: dict[str, Any], kind: str, title: str) -> dict[str, Any] | None:
    return next((node for node in graph.get("nodes") or [] if node["kind"] == kind and node["title"] == title), None)


def _fact(node: dict[str, Any] | None, name: str) -> str | None:
    return next((value for known, value in (node or {}).get("facts") or [] if known == name), None)


def _risk_of(graph: dict[str, Any], rank: int) -> dict[str, Any] | None:
    """The risk score of the unit a brief ranks at `rank`, by the link the graph holds."""
    unit = next((n["id"] for n in graph.get("nodes") or [] if n["kind"] == "operator" and n.get("rank") == rank), None)
    scores = {n["id"]: n for n in graph.get("nodes") or [] if n["kind"] == "risk"}
    return next((scores[e["source"]] for e in graph.get("edges") or [] if e["target"] == unit and e["source"] in scores),
                None)


def _rule_name(graph: dict[str, Any], section: str) -> str:
    title = _fact(_node(graph, "rule", f"Rule {section}"), "Title")
    return f"{section} {title.rstrip('.')}" if title else section


def _list(rows: list[tuple[str, str]], numbered: bool) -> None:
    """A ranked list whose numbers look like the ones in the picture. Each row is a title, escaped here, and HTML
    this module made."""
    items = "".join(f"<li><b>{html.escape(title)}</b>{more}</li>" for title, more in rows)
    st.html(f'<ol class="found{"" if numbered else " unranked"}">{items}</ol>')


def _count(number: str | None, one: str, many: str) -> str | None:
    return None if number is None else f"{number} {one if number == '1' else many}"


def render_units(brief: dict[str, Any], graph: dict[str, Any]) -> None:
    """The units a brief ranks, each with its figures from the graph and the rules to check there."""
    rows = []
    for unit in brief.get("ranking") or []:
        risk = _risk_of(graph, int(unit.get("rank", 0)))
        found, miles = (_fact(risk, "Significant incidents"), _fact(risk, "Miles of pipe"))
        more = ""
        if found is not None and miles is not None:
            count = _count(found, "significant incident", "significant incidents")
            more += f"<span>{html.escape(f'{count} on {miles} miles of pipe')}</span>"
        rules = [str(rule.get("section", "?")) for rule in unit.get("rules_to_check") or []]
        more += '<span class="to-check">Rules to check:</span>' if rules else (
            "<span>The agents named no rule to check here.</span>")
        for section in rules[:RULES_SHOWN]:
            title = _rule_name(graph, section).removeprefix(section).strip()
            more += f'<span class="rule"><i>{html.escape(section)}</i>{html.escape(title)}</span>'
        if len(rules) > RULES_SHOWN:
            more += f"<span>and {len(rules) - RULES_SHOWN} more, under Why</span>"
        rows.append((str(unit.get("operator_name", "?")), more))
    _list(rows, numbered=True)
    st.caption(f"{SIGNIFICANT} {ALLEGED}")


def render_result(answer: dict[str, Any], graph: dict[str, Any]) -> None:
    """The result of an answer: a number, a word, or a list, with the names the graph has for the items' IDs."""
    result = answer.get("result") or {}
    items = [str(item) for item in result.get("items") or []]
    if items:
        titles = {}
        for node in graph.get("nodes") or []:
            number = _fact(node, "Operator ID") if node["kind"] == "operator" else None
            if number:
                titles[number] = f"{node['title']} (operator {number})"
            if node["kind"] == "rule":
                section = node["title"].removeprefix("Rule ")
                titles[section] = _rule_name(graph, section)
        rows = [(titles.get(item, item), "") for item in items]
        if len(rows) == 1:
            st.html(f'<p class="value">{html.escape(rows[0][0])}</p>')
            return _first_claims(answer)
        numbered = result.get("kind") == "ranking"
        _list(rows[:ITEMS_SHOWN], numbered)
        if len(rows) > ITEMS_SHOWN:
            with st.expander(f"Show the other {len(rows) - ITEMS_SHOWN}"):
                st.markdown("\n".join(f"{n}. {plain(title)}" for n, (title, _) in
                                      enumerate(rows[ITEMS_SHOWN:], start=ITEMS_SHOWN + 1)))
    elif result.get("value") is not None:
        value = result["value"]
        if isinstance(value, bool):
            shown = "Yes" if value else "No"
        else:
            shown = f"{value:,.2f}".rstrip("0").rstrip(".") if isinstance(value, float) else readable(value)
        st.html(f'<p class="value">{html.escape(shown)}</p>')
        _first_claims(answer)
    elif answer.get("claims") and graph.get("nodes"):  # no single result: the sentences are the answer
        _first_claims(answer, SENTENCES_SHOWN)
    elif answer.get("removed_claims") and not answer.get("claims"):
        st.markdown(f"**The agents found no answer that passed the check.** {TRY}")
    else:
        st.markdown(f"**The agents found nothing in the graph that answers this.** {TRY}")


def _first_claims(answer: dict[str, Any], most: int = 2) -> None:
    """The first sentences of an answer whose result is one word or number, which says little alone."""
    for claim in (answer.get("claims") or [])[:most]:
        st.markdown(_cited(claim.get("text", ""), claim.get("evidence")))


def _cited(text: Any, evidence: Any) -> str:
    return f"{plain(readable(text))} \\[{plain(', '.join(map(str, evidence or [])))}\\]"


def render_reasons(result: dict[str, Any]) -> None:
    """The agents' own sentences, each with the evidence it cites."""
    st.caption("What the agents wrote, with long numbers rounded and codes spelled out. The code in brackets is the "
               "search a sentence rests on, listed under Evidence.")
    if not is_brief(result):
        st.markdown("\n".join(f"- {_cited(c.get('text', ''), c.get('evidence'))}" for c in result.get("claims") or [])
                    or "No claim passed the check.")
        return
    for unit in result.get("ranking") or []:
        st.markdown(f"**{plain(unit.get('rank', '?'))}\\. {plain(unit.get('operator_name', '?'))}** "
                    f"(operator {plain(unit.get('operator', '?'))})")
        lines = [f"- {_cited(r.get('text', ''), r.get('evidence'))}" for r in unit.get("reasons") or []]
        lines += [f"- Rule to check, {plain(rule.get('section', '?'))}: {_cited(rule.get('why', ''), rule.get('evidence'))}"
                  for rule in unit.get("rules_to_check") or []]
        st.markdown("\n".join(lines))
    st.caption(ALLEGED)


def render_limits(result: dict[str, Any]) -> None:
    """What to keep in mind, and what the check took out."""
    if result.get("caveats"):
        st.markdown("\n".join(f"- {plain(readable(caveat))}" for caveat in result["caveats"]))
    removed = result.get("removed_claims") or []
    if removed:
        st.markdown(f"**Removed by the check.** {len(removed)} of the agents' claims didn't match the records "
                    "they cited, so they are not part of the answer:")
        st.markdown("\n".join(f"- {plain(readable(claim))}" for claim in removed))
    if not result.get("caveats") and not removed:
        st.markdown("The agents named no limits, and every claim passed the check.")


def render_record(item: dict[str, Any]) -> None:
    """A record as `describe_record` returned it: the allow-listed properties, or that it isn't there."""
    values = item.get("values") or {}
    if not values.get("found"):
        st.caption(f"Record not found in the graph build {plain(item.get('build_id', '?'))}.")
        return
    if values.get("kind") in ALLEGED_KINDS:
        st.caption(RECORD_ALLEGED)
    st.json(values.get("properties") or {})


def short(iri: Any) -> str:
    """A record's IRI without the part they all share."""
    return str(iri).split("/id/", 1)[-1]


def render_evidence(ledger: list[dict[str, Any]], describe: Callable[[str], dict[str, Any]], scope: str,
                    openable: Callable[[str], bool]) -> None:
    """Every search the agents ran: what it did, what it returned, and the records it came from, each of which opens.
    A source that isn't `openable` is named, with no button."""
    st.caption("Every search the agents ran for this answer, with what came back. A claim may only cite these.")
    records: dict[str, dict[str, Any]] = st.session_state.setdefault("records", {})
    for number, item in enumerate(ledger or []):
        tool = item.get("tool", "?")
        with st.expander(f"{plain(item.get('evidence_id', '?'))}: {plain(did(tool, item.get('arguments')))}"):
            st.caption(f"Tool {plain(tool)}, graph build {plain(item.get('build_id', '?'))}, "
                       f"retrieved {plain(item.get('retrieved_at', '?'))}")
            st.json({"arguments": item.get("arguments") or {}, "values": item.get("values") or {}}, expanded=1)
            sources = item.get("sources") or []
            closed = [plain(short(source)) for source in sources if not openable(source)]
            if closed:
                st.caption("From: " + ", ".join(closed))
            with st.container(horizontal=True):
                for index, source in enumerate(sources):
                    if openable(source) and st.button(f"Open {plain(short(source))}", type="tertiary",
                                                      key=f"{scope}|{number}|{index}|{source}"):
                        try:
                            records[f"{item.get('build_id', '?')}|{source}"] = describe(source)
                        except Exception as failure:  # noqa: BLE001  shown as a message, never an error page
                            st.warning(f"The record couldn't be opened: {plain(type(failure).__name__)}.")
            for source in dict.fromkeys(sources):
                if f"{item.get('build_id', '?')}|{source}" in records:
                    st.markdown(f"**{plain(short(source))}**")
                    render_record(records[f"{item.get('build_id', '?')}|{source}"])
