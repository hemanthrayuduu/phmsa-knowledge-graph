import pytest

from phmsa_kg import build
from phmsa_kg.build import SignificanceMismatch, significance_agreement
from phmsa_kg.load.neo4j_loader import reconcile


def test_agreement_lists_each_disagreement(tiny_facts):
    marshall, _leak = tiny_facts.incidents
    assert significance_agreement(tiny_facts, {marshall.iri: ["cost of at least $50,000 in 1984 dollars"]}) == (2, [])
    assert significance_agreement(tiny_facts, {}) == (2, [marshall.iri])


@pytest.mark.data
def test_mismatch_keeps_latest(tmp_path, monkeypatch):
    (tmp_path / "latest.txt").write_text("slice-previous")
    monkeypatch.setattr(build, "significance", lambda graph: {})  # the rule finds nothing: Marshall disagrees
    with pytest.raises(SignificanceMismatch):
        build.build_slice(build_dir=tmp_path, load_neo4j=False)
    assert (tmp_path / "latest.txt").read_text() == "slice-previous"


def test_reconcile_names_each_mismatch():
    assert reconcile({"Incident": 2, "Section": 1}, {"Incident": 1, "Section": 1},
                     "Neo4j") == ["Incident: 2 in the build, 1 in Neo4j"]


@pytest.mark.data
def test_build_everything(tmp_path):
    result = build.build_slice(build_dir=tmp_path, operators=None, load_neo4j=False)
    c = result.counts
    assert (c["incidents"], c["cases"], c["alleged_violations"], c["mileage"]) == (8062, 5089, 17852, 50937)
    assert c["significance_agreement"] == "8062/8062"
    assert result.build_id.startswith("all-") and (result.out_dir / "facts.json").exists()
    assert all(line.startswith("mileage ") for line in (result.out_dir / "quarantine.txt").read_text().splitlines())
