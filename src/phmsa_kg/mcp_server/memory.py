"""Saved investigations: the one write of the agent layer (D6, D41), and the recall that reads them back.

`save_investigation` writes one `Investigation` node with a fixed set of properties, through one fixed query in one
write transaction, and links it `ABOUT` its operators and `CITES` its sources. Its operators and sources come from what
it is given: the IRIs in the evidence the result's claims cite. Saving is for checked work only: the citation check runs
again on the result against the ledger given with it, and one claim that fails refuses the save. A saved investigation
is never overwritten. `saved_by` says who saved it: the agents' code, straight to Neo4j after its own check (`agent`),
or any MCP client through the server's tool (`client`), whose ledger only it vouches for. No model is ever given the
save. `recall_investigations` is a read like every other tool; it leaves out what clients saved unless asked, and says
when an investigation was made on another build than the one Neo4j holds.

A rebuild deletes every node the links point at, so `load.neo4j_loader.relink_investigations` makes them again from the
stored lists after each load.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from neo4j import unit_of_work

from phmsa_kg import config
from phmsa_kg.agents.brief import check_saved
from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.ids import BUILD_ID, build_iri, investigation_iri, operator_iri, run_iri
from phmsa_kg.mcp_server import guards
from phmsa_kg.mcp_server.evidence import Evidence, evidence

SETUPS = ("single", "multi")
SAVERS = ("agent", "client")  # who saved an investigation: the agents' code, or an MCP client
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")  # what an investigation's IRI may end with
OPERATOR = config.ID + "operator/"
RECALLED = 5

# Create only: when the IRI is saved already, no row comes back and nothing is written.
SAVE = """
OPTIONAL MATCH (saved:Investigation {iri: $iri})
WITH count(saved) AS existing
WHERE existing = 0
MERGE (i:Investigation {iri: $iri})
ON CREATE SET i = $properties
WITH i
CALL (i) {
  MATCH (o:Operator) WHERE o.iri IN $operators
  MERGE (i)-[:ABOUT]->(o)
}
CALL (i) {
  MATCH (s) WHERE s.iri IN $sources AND NOT s:Investigation
  MERGE (i)-[:CITES]->(s)
}
RETURN i.iri AS iri
"""

RECALL = """
MATCH (i:Investigation) WHERE $operator IN i.operators AND ($everyone OR i.saved_by = 'agent')
RETURN i.iri AS iri, i.question AS question, i.setup AS setup, i.as_of AS as_of, i.build_id AS build_id,
       i.created_at AS created_at, i.brief_json AS brief_json, coalesce(i.saved_by, 'client') AS saved_by
ORDER BY i.created_at DESC, i.iri LIMIT $k
"""


LEDGER = "MATCH (i:Investigation {iri: $iri}) RETURN i.ledger_json AS ledger_json"

# What the agents saved, for a page to list, newest first: the newest of each question and setup, and no client's.
LISTED = """
MATCH (i:Investigation) WHERE i.saved_by = 'agent'
WITH i ORDER BY i.created_at DESC, i.iri
WITH i.question AS question, i.setup AS setup, collect(i)[0] AS newest
RETURN newest.iri AS iri, question, setup, newest.created_at AS created_at
ORDER BY created_at DESC, iri
"""

OPENED = """
MATCH (i:Investigation {iri: $iri}) WHERE i.saved_by = 'agent'
RETURN i.iri AS iri, i.question AS question, i.setup AS setup, i.as_of AS as_of, i.build_id AS build_id,
       i.created_at AS created_at, i.saved_by AS saved_by, i.brief_json AS brief_json, i.ledger_json AS ledger_json
"""


class InvestigationRefused(ValueError):
    """What was given can't be saved as an investigation, and why."""


def _unique(values: Iterator[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for inner in value.values():
            yield from _strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner)
    elif isinstance(value, str):
        yield value


def cited_ids(result: Any) -> list[str]:
    """Every evidence ID the result cites, in order: the `evidence` list of each claim, reason and rule."""
    found: list[str] = []
    if isinstance(result, dict):
        for key, inner in result.items():
            if key == "evidence" and isinstance(inner, list):
                found += [str(evidence_id) for evidence_id in inner]
            else:
                found += cited_ids(inner)
    elif isinstance(result, list):
        for inner in result:
            found += cited_ids(inner)
    return _unique(iter(found))


def links_of(result: dict, ledger: list[dict]) -> tuple[list[str], list[str]]:
    """The operators an investigation is about and the sources it cites. The sources are the IRIs of the evidence its
    claims cite. Its operators are the ranked units of a brief, and every operator IRI in the evidence it cites."""
    by_id = {item.get("evidence_id"): item for item in ledger if isinstance(item, dict)}
    cited = [by_id[evidence_id] for evidence_id in cited_ids(result) if evidence_id in by_id]
    sources = _unique(source for item in cited for source in item.get("sources") or []
                      if isinstance(source, str) and source.startswith(config.ID))
    ranked = [str(unit.get("operator", "")).strip() for unit in result.get("ranking") or [] if isinstance(unit, dict)]
    operators = [operator_iri(int(operator)) if operator.isascii() and operator.isdecimal() else operator
                 for operator in ranked]
    operators += [text for item in cited for text in _strings(item.get("values"))]
    operators += sources
    return _unique(operator for operator in operators if operator.startswith(OPERATOR)), sources


class Memory:
    def __init__(self, graph):
        self.graph = graph  # GraphTools: its driver, and its read transactions

    def save_investigation(self, result: dict[str, Any], ledger: list[dict[str, Any]], run: dict[str, Any], *,
                           saved_by: str = "client") -> dict[str, str]:
        """Write one Investigation node and its ABOUT and CITES links in one write transaction. `result` is the
        checked brief or answer, `ledger` its evidence items, and `run` the run that made it: `run_id`, `setup`
        (single or multi), `model` and `prompt_versions`. `saved_by` is `agent` only when the agents' own code
        saves. Refused (InvestigationRefused) when a claim of the result fails the citation check against `ledger`,
        or when an investigation with that run_id is saved already. Returns the investigation's IRI."""
        run_id, setup = str(run.get("run_id", "")), run.get("setup", "single")
        if saved_by not in SAVERS:
            raise InvestigationRefused(f"saved_by must be one of {', '.join(SAVERS)}.")
        if not RUN_ID.fullmatch(run_id):
            raise InvestigationRefused("run.run_id must be letters, digits, - and _ only, like 20261120T140311Z-a1b2.")
        if setup not in SETUPS:
            raise InvestigationRefused(f"run.setup must be one of {', '.join(SETUPS)}.")
        if not isinstance(result.get("question"), str) or not result["question"].strip():
            raise InvestigationRefused("The result has no question.")
        build_id = str(result.get("build_id") or "")
        if not BUILD_ID.fullmatch(build_id):
            raise InvestigationRefused("The result's build_id must be a build's ID, like all-20261116T024007Z.")
        try:
            held = EvidenceLedger.of(ledger)
        except ValueError as invalid:  # a pydantic ValidationError is one
            raise InvestigationRefused(f"The ledger isn't a list of evidence items with their IDs: "
                                       f"{type(invalid).__name__}.") from None
        failures = check_saved(result, held)
        if failures:  # named by place, without their text
            failed = ", ".join(line.split(' "')[0] for line in failures)
            raise InvestigationRefused(f"Only checked work is saved, and against the ledger given these fail the "
                                       f"citation check: {failed}.")
        operators, sources = links_of(result, ledger)
        created = datetime.now(UTC).isoformat(timespec="seconds")
        iri = investigation_iri(run_id)
        properties = {
            "iri": iri, "question": result["question"], "setup": setup, "as_of": str(result.get("as_of") or ""),
            "build_id": build_id, "created_at": created, "brief_json": json.dumps(result),
            "ledger_json": json.dumps(ledger), "operators": operators, "sources": sources,
            "prov_generated_at": created, "prov_was_generated_by": run_iri(run_id), "prov_used": build_iri(build_id),
            "model": str(run.get("model") or "unknown"),
            "prompt_versions": [str(version) for version in run.get("prompt_versions") or []], "saved_by": saved_by}

        def write(tx) -> str | None:
            rows = tx.run(SAVE, iri=iri, properties=properties, operators=operators, sources=sources).data()
            return rows[0]["iri"] if rows else None

        with self.graph.driver.session(max_transaction_retry_time=guards.RETRY_TIME) as session:
            saved = session.execute_write(unit_of_work(timeout=guards.TIMEOUT)(write))
        if saved is None:
            raise InvestigationRefused(f"An investigation {iri} is saved already, and a saved investigation is never "
                                       "overwritten.")
        return {"iri": saved}

    def recall_investigations(self, operator_id: int, k: int = RECALLED,
                              include_client_saved: bool = False) -> Evidence:
        """The latest k investigations about an operator, newest first, each with its result, its build, who saved
        it, and `earlier_build` true when that isn't the build Neo4j holds now. Those an MCP client saved are left out
        unless `include_client_saved`."""
        k, operator = max(1, min(k, guards.MAX_ROWS)), operator_iri(operator_id)

        def work(tx):
            return tx.run(RECALL, operator=operator, k=k, everyone=include_client_saved).data()

        rows, build = self.graph._read(work)
        found = [{"iri": row["iri"], "question": row["question"], "setup": row["setup"], "as_of": row["as_of"],
                  "build_id": row["build_id"], "created_at": row["created_at"], "saved_by": row["saved_by"],
                  "earlier_build": row["build_id"] != build, "result": json.loads(row["brief_json"] or "null")}
                 for row in rows]
        values = {"operator_id": operator_id, "found": bool(found), "loaded_build": build, "investigations": found}
        arguments = {"operator_id": operator_id, "k": k, "include_client_saved": include_client_saved}
        return evidence("recall_investigations", arguments, values, [row["iri"] for row in found], build)

    def ledger_of(self, iri: str) -> list[dict[str, Any]]:
        """The evidence ledger an investigation was saved with, for the app's evidence panel. Code reads it; it is
        not a tool, and no model is given it. An empty list when there is no such investigation."""
        rows, _ = self.graph._read(lambda tx: tx.run(LEDGER, iri=iri).data())
        return json.loads(rows[0]["ledger_json"] or "[]") if rows else []

    def listed(self) -> list[dict[str, Any]]:
        """The investigations the agents saved, the newest of each question and setup, without their results. Code
        reads it for the app; it is not a tool."""
        rows, _ = self.graph._read(lambda tx: tx.run(LISTED).data())
        return rows

    def opened(self, iri: str) -> dict[str, Any] | None:
        """One investigation the agents saved, as `recall_investigations` shapes it, with its ledger; None when there
        is no such one. Code reads it for the app; it is not a tool."""
        rows, build = self.graph._read(lambda tx: tx.run(OPENED, iri=iri).data())
        if not rows:
            return None
        row = dict(rows[0])
        row["result"] = json.loads(row.pop("brief_json") or "null")
        row["ledger"] = json.loads(row.pop("ledger_json") or "[]")
        return {**row, "earlier_build": row["build_id"] != build}
