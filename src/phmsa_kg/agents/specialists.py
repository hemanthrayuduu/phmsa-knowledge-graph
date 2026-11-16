"""The specialists: each is a tool loop that holds only its own tools, all recording into one evidence ledger.

They run on the domain server's tools alone (never the official Neo4j server): the graph analyst gets the guarded
`cypher` for anything no domain tool covers, and the rules expert the domain `sparql`. `save_investigation` is offered
to none. There is no separate SHACL tool for the compliance checker: every loaded record has already passed the SHACL
gate, so a per-record check would always pass.

Each runs at effort medium, for at most `MAX_ITERATIONS` turns. The investigation's tool-call cap is the ledger's.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.agents.mcp_client import ToolBox
from phmsa_kg.agents.single import _tool_loop
from phmsa_kg.agents.supervisor import Step
from phmsa_kg.llm.trace import Trace

MAX_ITERATIONS = 8
TOOLS: dict[str, list[str]] = {
    "graph_analyst": ["rank_operators", "explain_score", "incident_rates", "incident_counts", "operator_communities",
                      "operator_community", "similar_operators", "operator_profile", "enforcement_history",
                      "find_operator", "search_narratives", "narrative_evidence", "recall_investigations", "cypher"],
    "rules_expert": ["sections_for_topic", "follow_references", "section_text", "cited_sections", "sparql"],
    "compliance_checker": ["check_significance", "section_text", "describe_record"],
}
PROMPT_OF = {"graph_analyst": "graph-analyst-v1", "rules_expert": "rules-expert-v1",
             "compliance_checker": "compliance-checker-v1"}


def task_content(step: Step, needed: dict[str, str], as_of: date | None) -> str:
    """What a specialist is asked: its task and inputs, and the notes of the steps it depends on."""
    content = f"Task: {step.task}"
    if step.inputs:
        content += "\n\nInputs:\n" + "\n".join(f"- {name}: {value}" for name, value in step.inputs.items())
    if needed:
        content += "\n\nNotes from the steps this one depends on (the evidence IDs in them are in the ledger):\n"
        content += "\n".join(f"[{step_id}] {notes}" for step_id, notes in needed.items())
    if as_of is not None:
        content += f"\n\nAnswer as of {as_of.isoformat()}: facts dated after it don't count."
    return content


async def run_step(step: Step, needed: dict[str, str], tools: ToolBox, client: Any, ledger: EvidenceLedger,
                   trace: Trace, as_of: date | None = None) -> str:
    """Run one step's specialist to the end and return its notes. Every tool result lands in `ledger`."""
    version = PROMPT_OF[step.specialist]
    runner_tools = tools.runner_tools(ledger, TOOLS[step.specialist], trace, role=step.specialist.replace("_", "-"),
                                      prompt_version=version, as_of=as_of)
    return await _tool_loop(client, version, runner_tools, task_content(step, needed, as_of), trace, MAX_ITERATIONS)

