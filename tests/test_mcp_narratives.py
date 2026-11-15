"""The narrative tools: one incident's evidence, and the search over chunks (made-up sentences only)."""

import json

import numpy as np
import pytest
import yaml
from test_mcp_server import ReadDriver, call, text_of

from phmsa_kg import config
from phmsa_kg.embed import StubEmbedder
from phmsa_kg.facts.chunks import narrative_chunks, rule_chunks
from phmsa_kg.ids import incident_iri
from phmsa_kg.load.neo4j_loader import create_vector_indexes, load, to_rows
from phmsa_kg.mcp_server import guards
from phmsa_kg.mcp_server import narrative_tools as nt
from phmsa_kg.mcp_server.server import build_server

MAPPING = yaml.safe_load(config.MAPPING_FILE.read_text())
IRI = incident_iri("hl", "20100181")


def coded(read=None):
    return [{"iri": IRI, "date": "2010-03-01", "category": "CORROSION FAILURE", "detail": "EXTERNAL CORROSION",
             "read_category": read}]


def evidence_driver(read=None):
    return ReadDriver({
        nt.CODED: coded(read),
        nt.CHUNKS: [{"iri": f"{IRI}/chunk/1", "n": 1, "text": "A made-up first sentence."},
                    {"iri": f"{IRI}/chunk/2", "n": 2, "text": "A made-up second sentence."}],
        nt.FINDINGS: [{"iri": f"{IRI}/finding/1", "type": "action_taken", "quote": "A made-up second sentence.",
                       "start": 26, "end": 52}]})


def test_narrative_evidence_flags_a_disagreement_in_code():
    agree = call(build_server(evidence_driver("corrosion failure")), "narrative_evidence",
                 {"incident": "hl/20100181"}).structured_content
    clash = call(build_server(evidence_driver("EXCAVATION DAMAGE")), "narrative_evidence",
                 {"incident": "hl/20100181"}).structured_content
    none = call(build_server(evidence_driver()), "narrative_evidence", {"incident": "hl/20100181"}).structured_content

    assert agree["values"]["reading_disagrees_with_code"] is False  # case doesn't make a disagreement
    assert clash["values"]["reading_disagrees_with_code"] is True
    assert clash["values"]["read_cause_category"] == "EXCAVATION DAMAGE"
    assert none["values"]["reading_disagrees_with_code"] is None  # no reading, so nothing to compare
    values = clash["values"]
    assert values["coded_cause"] == {"category": "CORROSION FAILURE", "detail": "EXTERNAL CORROSION"}
    assert [c["n"] for c in values["chunks"]] == [1, 2]
    assert values["findings"] == [{"type": "action_taken", "quote": "A made-up second sentence.", "start": 26,
                                   "end": 52}]
    assert clash["sources"][0] == IRI and len(clash["sources"]) == 4
    assert nt.disagrees("A", "B") and nt.disagrees(None, "B") is None


def test_narrative_evidence_hides_a_later_incident_and_a_missing_one():
    later = call(build_server(evidence_driver()), "narrative_evidence",
                 {"incident": "hl/20100181", "as_of": "2009-12-31"}).structured_content
    missing = call(build_server(ReadDriver()), "narrative_evidence", {"incident": "hl/1"}).structured_content

    assert later["values"] == {"found": False} and missing["values"] == {"found": False}


def test_search_narratives_without_a_model_says_no_vector_index():
    item = call(build_server(ReadDriver()), "search_narratives", {"text": "a made-up leak"}).structured_content

    assert item["values"] == {"found": False, "reason": "no vector index"} and item["sources"] == []
    online = ReadDriver()  # the index query answers nothing: the index isn't there
    stub = call(build_server(online, embedder=StubEmbedder(dim=8)), "search_narratives",
                {"text": "a made-up leak"}).structured_content
    assert stub["values"]["reason"] == "no vector index"


def test_search_narratives_takes_filters_as_parameters():
    driver = ReadDriver({nt.NARRATIVE_INDEX: [{"name": "narrative_chunks"}],
                         nt.SEARCH: [{"incident": IRI, "iri": f"{IRI}/chunk/1", "n": 1, "text": "A made-up sentence.",
                                      "score": 0.9, "date": "2010-03-01"}]})

    item = call(build_server(driver, embedder=StubEmbedder(dim=8)), "search_narratives",
                {"text": "a made-up leak", "system": "hl", "state": "tx", "k": 3}).structured_content

    query, params = next(a for a in driver.asked if a[0] == nt.SEARCH)
    assert query == nt.SEARCH and params["system"] == "hl" and params["state"] == "TX" and params["k"] == 3
    assert len(params["vector"]) == 8 and "$" in query and "made-up" not in query
    assert item["values"]["chunks"][0]["incident"] == IRI and item["values"]["model"] == "stub-embedder"
    assert "no vector" not in json.dumps(item)
    assert call(build_server(driver, embedder=StubEmbedder(dim=8)), "search_narratives",
                {"text": "x", "bogus": 1}).is_error


@pytest.mark.neo4j
def test_search_narratives_with_the_stub_embedder(neo4j_driver, every_kind_of_fact):
    facts = every_kind_of_fact
    chunks = [c for i in facts.incidents for c in narrative_chunks(i.iri, f"The made-up narrative of {i.iri}.")]
    chunks += rule_chunks(facts)
    stub = StubEmbedder(dim=16)
    vectors = np.array(stub.embed([c.text for c in chunks]), dtype=np.float32)
    nodes, rels = to_rows(facts, {}, MAPPING, chunks, vectors)
    load(nodes, rels, neo4j_driver, MAPPING)
    create_vector_indexes(neo4j_driver, stub.dim)
    target = next(c for c in chunks if c.kind == "narrative")
    server = build_server(neo4j_driver, embedder=stub)

    hit = call(server, "search_narratives", {"text": target.text, "k": 2}).structured_content
    assert hit["values"]["found"] is True and hit["sources"][0] == target.parent_iri
    assert hit["values"]["chunks"][0]["score"] > 0.99
    first = next(i for i in facts.incidents if i.iri == target.parent_iri)
    none = call(server, "search_narratives", {"text": target.text, "state": "ZZ"}).structured_content
    assert none["values"]["found"] is False and "reason" not in none["values"]
    early = call(server, "search_narratives", {"text": target.text, "as_of": "1999-01-01"}).structured_content
    assert early["values"]["found"] is False
    one = call(server, "narrative_evidence", {"incident": first.iri}).structured_content
    assert one["values"]["found"] is True and one["values"]["chunks"], text_of(call(server, "describe_record",
                                                                                      {"iri": first.iri}))


def test_narrative_evidence_says_when_its_chunks_are_cut():
    many = [{"iri": f"{IRI}/chunk/{n}", "n": n, "text": f"Made-up sentence {n}."} for n in range(1, 52)]
    driver = ReadDriver({nt.CODED: coded(), nt.CHUNKS: many})

    cut = call(build_server(driver), "narrative_evidence", {"incident": "hl/20100181"}).structured_content["values"]
    whole = call(build_server(evidence_driver()), "narrative_evidence",
                 {"incident": "hl/20100181"}).structured_content["values"]

    assert len(cut["chunks"]) == guards.MAX_ROWS and cut["truncated"] is True
    assert next(p for q, p in driver.asked if q == nt.CHUNKS)["rows"] == guards.MAX_ROWS + 1  # one more, to know
    assert whole["truncated"] is False


def test_search_narratives_embeds_before_its_transaction():
    driver = ReadDriver({nt.NARRATIVE_INDEX: [{"name": "narrative_chunks"}]})
    inside = []

    class Watching(StubEmbedder):
        def embed(self, texts):
            inside.append(driver._reading)
            return super().embed(texts)

    result = call(build_server(driver, embedder=Watching(dim=8)), "search_narratives", {"text": "a made-up leak"})

    assert not result.is_error and inside == [False]  # the model's time doesn't count against the query's
