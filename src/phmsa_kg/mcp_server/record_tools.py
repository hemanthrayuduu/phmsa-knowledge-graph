"""`check_significance` and `describe_record`: one incident's significance by the project's rules, and a record's
properties from an allow-list.

Neither reads PHMSA's own significance flag, which is the answer key: significance here is `significance_reasons`, which
the SHACL-AF rules computed from the facts. The allow-lists name every property that may leave the server, so a property
added to the graph later stays out until someone adds it here.
"""

from __future__ import annotations

from phmsa_kg import config
from phmsa_kg.ids import incident_iri
from phmsa_kg.mcp_server.evidence import Evidence, evidence
from phmsa_kg.mcp_server.graph_tools import GraphTools

CRITERIA_FACTS = ("fatalities", "injuries", "cost_1984", "barrels", "hvl", "fire", "explosion", "system", "state")
SIGNIFICANCE = """
MATCH (i:Incident {iri: $iri})
RETURN i.iri AS iri, toString(i.date) AS date, i.significant AS significant,
       coalesce(i.significance_reasons, []) AS reasons, i.system AS system, i.state AS state,
       i.fatalities AS fatalities, i.injuries AS injuries, i.cost_1984 AS cost_1984, i.barrels AS barrels,
       i.hvl AS hvl, i.fire AS fire, i.explosion AS explosion
"""

# Each record kind: the Neo4j label, the property names that may be returned, and which of them are dates.
ALLOWED = {
    "incident": ("Incident", ("system", "report_number", "date", "state", "line_pipe", "fatalities", "injuries",
                              "cost_1984", "barrels", "hvl", "fire", "explosion", "significant", "significance_reasons",
                              "gathering_type", "offshore", "installation_year", "material"), {"date"}),
    "case": ("EnforcementCase", ("cpf", "case_type", "opened", "region", "status", "closed", "proposed_penalty",
                                 "assessed_penalty", "final_order"), {"opened", "closed", "final_order"}),
    "violation": ("AllegedViolation", ("citation", "section_number", "paragraph", "paragraph_exact", "version_iri",
                                       "wording_may_differ"), set()),
    "section": ("Section", ("number", "part", "title", "subpart", "subpart_title", "stub"), set()),
    "operator": ("Operator", ("operator_id", "name", "aliases"), set()),
}
KINDS = {"incident": "incident", "case": "case", "cfr": "section", "operator": "operator"}


def incident_iri_of(incident: str) -> str:
    """The IRI of an incident given as its system and report number (`hl/20100181`) or as its IRI."""
    if incident.startswith(config.ID):
        return incident
    system, slash, number = incident.partition("/")
    if not (slash and system and number):
        raise ValueError(f"An incident is its system and report number, like hl/20100181, or its IRI; got {incident!r}.")
    return incident_iri(system, number)


def kind_of(iri: str) -> str | None:
    """The record kind an IRI names, by its path under the project's ID namespace."""
    if not iri.startswith(config.ID):
        return None
    parts = iri[len(config.ID):].split("/")
    if parts[0] == "case" and "violation" in parts[2:3]:
        return "violation"
    return KINDS.get(parts[0])


def describe_query(kind: str) -> str:
    label, names, dates = ALLOWED[kind]
    columns = ", ".join(f"toString(n.{name}) AS {name}" if name in dates else f"n.{name} AS {name}" for name in names)
    return f"MATCH (n:{label} {{iri: $iri}}) RETURN n.iri AS iri, {columns}"


class RecordTools:
    def __init__(self, graph: GraphTools):
        self.graph = graph

    def check_significance(self, incident: str) -> Evidence:
        """Whether an incident is significant by the project's rules, which criteria fired and the facts they used.
        `incident` is `hl/20100181` (system and report number) or an incident IRI."""
        iri = incident_iri_of(incident)

        def work(tx):
            return tx.run(SIGNIFICANCE, iri=iri).data()

        rows, build = self.graph._read(work)
        arguments = {"incident": incident}
        if not rows:
            return evidence("check_significance", arguments, {"found": False}, [], build)
        row = rows[0]
        values = {"found": True, "significant": bool(row["significant"]), "criteria": list(row["reasons"]),
                  "date": row["date"], "facts": {name: row[name] for name in CRITERIA_FACTS},
                  "basis": "the project's significance rules (significance_reasons); PHMSA's own flag is not read"}
        return evidence("check_significance", arguments, values, [row["iri"]], build)

    def describe_record(self, iri: str) -> Evidence:
        """The allow-listed properties of an incident, enforcement case, alleged violation, section or operator."""
        arguments = {"iri": iri}
        kind = kind_of(iri)
        if kind is None:
            raise ValueError("The IRI isn't an incident, case, alleged violation, section or operator of this graph.")
        query = describe_query(kind)

        def work(tx):
            return tx.run(query, iri=iri).data()

        rows, build = self.graph._read(work)
        if not rows:
            return evidence("describe_record", arguments, {"found": False, "kind": kind}, [], build)
        names = ALLOWED[kind][1]  # the allow-list again: a row can't add a property the query didn't name
        properties = {name: rows[0][name] for name in names if rows[0].get(name) is not None}
        return evidence("describe_record", arguments, {"found": True, "kind": kind, "properties": properties},
                        [rows[0]["iri"]], build)
