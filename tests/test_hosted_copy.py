"""What a hosted copy of the graph may hold: no incident narrative, and no saved investigation that quotes one."""

import json

import pytest

from phmsa_kg.load.hosted_copy import shareable


def investigation(tool="rank_operators", arguments=None, claim="A score of 9.5"):
    return {"iri": "i1", "question": "Which first?", "brief_json": json.dumps({"claims": [{"text": claim}]}),
            "ledger_json": json.dumps([{"tool": tool, "arguments": arguments or {}, "values": {}}])}


def test_a_narrative_is_never_copied():
    assert not shareable("NarrativeChunk", {"iri": "n1", "text": "A valve leaked."})


@pytest.mark.parametrize("tool", ["narrative_evidence", "search_narratives"])
def test_an_investigation_that_read_a_narrative_is_left_out(tool):
    assert not shareable("Investigation", investigation(tool))


def test_an_investigation_whose_own_query_read_narratives_is_left_out():
    query = "MATCH (c:NarrativeChunk) RETURN c.text LIMIT 1"
    assert not shareable("Investigation", investigation("cypher", {"query": query}))


def test_an_investigation_that_names_a_person_is_left_out():
    assert not shareable("Investigation", investigation(claim="The report was filed by Mr. Example Person."))


def test_everything_else_is_copied():
    assert shareable("Investigation", investigation())
    assert shareable("Operator", {"iri": "o1", "name": "ACME PIPELINE CO"})
