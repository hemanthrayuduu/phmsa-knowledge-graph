import pytest

from phmsa_kg.ask import ask, ask_neo4j_cq3, latest_graph
from phmsa_kg.build import build_slice


@pytest.mark.data
def test_slice_answers(raw_dir, tmp_path):
    r = build_slice(build_dir=tmp_path, load_neo4j=False)
    assert r.counts["incidents"] == 803 and r.counts["cases"] == 146 and r.counts["alleged_violations"] == 452
    assert r.counts["mileage"] == 554 and not r.neo4j_loaded
    g = latest_graph(tmp_path)
    cq1 = ask("cq1", g)
    assert len({row["number"] for row in cq1}) == 22
    assert {"number": "195.573", "refers_to": "195.452"} in [{k: row[k] for k in ("number", "refers_to")} for row in cq1]
    cq2 = ask("cq2", g, incident="hl/20100181")
    assert cq2[0]["significant"] is True and cq2[0]["phmsa_flag"] is True
    assert {row["reason"] for row in cq2} == {"at least 50 barrels of another liquid",
                                              "cost of at least $50,000 in 1984 dollars"}
    cq3 = ask("cq3", g)
    assert (cq3[0]["number"], cq3[0]["count"]) == ("195.446", 4)


@pytest.mark.data
def test_build_without_neo4j(raw_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("NEO4J_PASSWORD", "wrong-password-on-purpose")
    r = build_slice(build_dir=tmp_path, load_neo4j=True)
    assert not r.neo4j_loaded and (r.out_dir / "facts.ttl").exists()


@pytest.mark.data
@pytest.mark.neo4j
def test_cq3_same_in_neo4j(raw_dir, tmp_path, neo4j_driver):
    build_slice(build_dir=tmp_path, load_neo4j=True)
    assert [(r["number"], r["count"]) for r in ask_neo4j_cq3(neo4j_driver)][:1] == [("195.446", 4)]
