from phmsa_kg.agents.ledger import EvidenceLedger


def test_ledger_numbers_items_in_order():
    ledger = EvidenceLedger("all-20261029T065350Z")
    first = ledger.record("rank_operators", {"state": "TX", "system": "hl"}, {"units": []}, [])
    second = ledger.record("section_text", {"section": "195.452"}, {"title": "Integrity management"},
                           ["https://example.org/cfr/49/195.452"])
    assert [first.evidence_id, second.evidence_id] == ["E1", "E2"]
    assert ledger.get("E2").tool == "section_text"
    assert [item.evidence_id for item in ledger.items] == ["E1", "E2"]
