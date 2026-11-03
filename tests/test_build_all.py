import pytest

from phmsa_kg import build, config
from phmsa_kg.build import SignificanceMismatch, significance_agreement
from phmsa_kg.facts.models import FactSet
from phmsa_kg.load.neo4j_loader import reconcile


@pytest.fixture(scope="module")
def everything(tmp_path_factory):
    """The full build of every operator, run once for the tests that read its result."""
    if not config.RAW_DIR.exists():
        pytest.skip("data/raw is not present (download the snapshot release)")
    return build.build_slice(build_dir=tmp_path_factory.mktemp("everything"), operators=None, load_neo4j=False)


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
def test_build_everything(everything):
    c = everything.counts
    assert (c["incidents"], c["cases"], c["alleged_violations"], c["mileage"]) == (8062, 5089, 17852, 50937)
    assert c["significance_agreement"] == "8062/8062"
    assert everything.build_id.startswith("all-") and (everything.out_dir / "facts.json").exists()
    assert all(line.startswith("mileage ")
               for line in (everything.out_dir / "quarantine.txt").read_text().splitlines())


@pytest.mark.data
def test_full_build_counts_part_191(everything):
    assert everything.counts["sections"] == 419  # 405 in Parts 192 and 195, and 14 in Part 191
    facts = FactSet.model_validate_json((everything.out_dir / "facts.json").read_text())
    stubs = {s.number for s in facts.sections if s.stub}
    live = {s.number for s in facts.sections if not s.stub}
    cited = [v for case in facts.cases for v in case.violations if (v.section_number or "").startswith("191.")]
    assert len(cited) == 271
    assert not [v.iri for v in cited if v.section_number in stubs]  # none stops at a title-only stub
    # 13 of the 14 sections cited link to a section with its text. The 14th, 191.27, is gone from today's CFR.
    assert {v.section_number for v in cited} - live == {"191.27"}
