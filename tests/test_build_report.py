import json

import pytest

from phmsa_kg import build as build_module
from phmsa_kg import config
from phmsa_kg.build import LinksBelowBaseline, build_slice
from phmsa_kg.ids import operator_iri
from phmsa_kg.snapshot.verify import load_snapshot
from phmsa_kg.validate.gate import GateFailed


def test_failed_build_keeps_latest(tmp_path, monkeypatch, tiny_facts_with_cases):
    monkeypatch.setattr(config, "LINK_BASELINES", tmp_path / "none.json")  # independent of the repository's baselines
    monkeypatch.setattr(build_module, "verify_snapshot", lambda data_dir, sources: load_snapshot())
    monkeypatch.setattr(build_module, "read_narratives", lambda *args: {})  # no raw file is read
    monkeypatch.setattr(build_module, "build_facts", lambda *args, **kwargs: tiny_facts_with_cases)
    good = build_slice(build_dir=tmp_path, load_neo4j=False)
    assert (good.out_dir / "build-report.md").exists()
    broken = tiny_facts_with_cases.model_copy(deep=True)
    broken.incidents[0].operator_iri = operator_iri(999999)  # an operator with no node fails the SHACL gate
    monkeypatch.setattr(build_module, "build_facts", lambda *args, **kwargs: broken)
    with pytest.raises(GateFailed):
        build_slice(build_dir=tmp_path, load_neo4j=False)
    assert (tmp_path / "latest.txt").read_text() == good.build_id
    failed = [d for d in tmp_path.iterdir() if d.is_dir() and d.name != good.build_id]
    assert len(failed) == 1
    assert all((failed[0] / name).exists() for name in ("gate-report.txt", "quarantine.txt", "build-report.md"))


def test_link_gate_applies_to_the_full_build_only(tmp_path, monkeypatch, tiny_facts_with_cases):
    baselines = tmp_path / "link-baselines.json"
    baselines.write_text(json.dumps({"citation_to_section": {"value": "0.9900"}}))  # tiny facts link 2 of 3
    monkeypatch.setattr(config, "LINK_BASELINES", baselines)
    monkeypatch.setattr(build_module, "verify_snapshot", lambda data_dir, sources: load_snapshot())
    monkeypatch.setattr(build_module, "read_narratives", lambda *args: {})  # no raw file is read
    monkeypatch.setattr(build_module, "build_facts", lambda *args, **kwargs: tiny_facts_with_cases)
    builds = tmp_path / "build"
    partial = build_slice(build_dir=builds, load_neo4j=False)  # a slice's rates are reported, not gated
    assert "Not gated" in (partial.out_dir / "build-report.md").read_text()
    with pytest.raises(LinksBelowBaseline):
        build_slice(build_dir=builds, operators=None, load_neo4j=False)
    assert (builds / "latest.txt").read_text() == partial.build_id
    failed = next(d for d in builds.iterdir() if d.name.startswith("all-"))
    report = (failed / "build-report.md").read_text()
    assert "## Failed" in report and "citation_to_section: 66.67% is more than 0.5 points below" in report
    assert (failed / "links.json").exists() and not (failed / "graphs").exists()


def _stub_build(tmp_path, monkeypatch, facts):
    monkeypatch.setattr(config, "LINK_BASELINES", tmp_path / "none.json")
    monkeypatch.setattr(build_module, "verify_snapshot", lambda data_dir, sources: load_snapshot())
    monkeypatch.setattr(build_module, "read_narratives", lambda *args: {})  # no raw file is read
    monkeypatch.setattr(build_module, "build_facts", lambda *args, **kwargs: facts)


def test_a_significance_mismatch_fails_the_build(tmp_path, monkeypatch, tiny_facts_with_cases):
    _stub_build(tmp_path, monkeypatch, tiny_facts_with_cases)
    good = build_slice(build_dir=tmp_path, load_neo4j=False)
    monkeypatch.setattr(build_module, "significance", lambda graph: {})  # the rule finds nothing: Marshall disagrees
    with pytest.raises(build_module.SignificanceMismatch):
        build_slice(build_dir=tmp_path, load_neo4j=False)
    assert (tmp_path / "latest.txt").read_text() == good.build_id
    failed = next(d for d in tmp_path.iterdir() if d.is_dir() and d.name != good.build_id)
    assert "disagrees with PHMSA's flag on 1 incidents" in (failed / "build-report.md").read_text()
    assert not (failed / "graphs").exists()


def test_the_report_lists_every_failure(tmp_path, monkeypatch, tiny_facts_with_cases):
    broken = tiny_facts_with_cases.model_copy(deep=True)
    broken.incidents[0].operator_iri = operator_iri(999999)  # fails the SHACL gate
    _stub_build(tmp_path, monkeypatch, broken)
    monkeypatch.setattr(build_module, "significance", lambda graph: {})  # and the significance check
    with pytest.raises(GateFailed):  # the first failure is the one raised
        build_slice(build_dir=tmp_path, load_neo4j=False)
    (failed,) = [d for d in tmp_path.iterdir() if d.is_dir()]
    report = (failed / "build-report.md").read_text()
    failures = report.split("## Failed")[1].split("##")[0]
    assert "The SHACL gate failed" in failures and "disagrees with PHMSA's flag" in failures
    assert not (tmp_path / "latest.txt").exists()
