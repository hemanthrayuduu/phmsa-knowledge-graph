from phmsa_kg.agents.ledger import EvidenceLedger
from phmsa_kg.mcp_server.evidence import evidence


def test_ledger_numbers_items_in_order():
    ledger = EvidenceLedger()
    first = ledger.record(evidence("rank_operators", {"state": "TX", "system": "hl"}, {"units": []}, [],
                                   "all-20261029T065350Z"))
    second = ledger.record(evidence("section_text", {"section": "195.452"}, {"title": "Integrity management"},
                                    ["https://example.org/cfr/49/195.452"], "all-20261029T065350Z").model_dump())
    assert [first.evidence_id, second.evidence_id] == ["E1", "E2"]
    assert ledger.get("E2").tool == "section_text"
    assert [item.evidence_id for item in ledger.items] == ["E1", "E2"]


def test_an_item_keeps_what_the_server_returned_and_the_ledger_takes_the_first_build():
    ledger = EvidenceLedger()
    assert ledger.build_id == "unknown"
    item = evidence("find_operator", {"name": "acme"}, {"found": False}, [], "b-1")
    recorded = ledger.record(item)
    later = ledger.record(evidence("find_operator", {"name": "acme"}, {"found": False}, [], "b-2"))
    assert recorded.model_dump() == {"evidence_id": "E1", **item.model_dump()}  # retrieved_at is the server's
    assert (ledger.build_id, later.build_id) == ("b-1", "b-2")  # each item keeps the build its tool read
    assert EvidenceLedger("b-0").build_id == "b-0"
