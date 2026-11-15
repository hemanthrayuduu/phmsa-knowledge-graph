"""Narrative and rule chunks. The texts here are made up; a real narrative is never printed or committed."""

import json

import numpy as np
import pytest
from conftest import gas_row, hl_row, write_incident_sheet

from phmsa_kg import config
from phmsa_kg.build import build_slice
from phmsa_kg.embed import StubEmbedder
from phmsa_kg.facts.chunks import Chunk, narrative_chunks, rule_chunks
from phmsa_kg.facts.models import FactSet, Paragraph, Section
from phmsa_kg.ids import incident_iri, paragraph_iri, section_iri
from phmsa_kg.ingest.narratives import UnscrubbedSnapshot, read_narratives

FIXTURES = config.ROOT / "tests/fixtures/data"
IRI = incident_iri("hl", "20100181")


def _sentences(count: int, words: int = 10) -> str:
    return " ".join(f"Sentence {i} " + " ".join(["word"] * (words - 2)) + "." for i in range(count))


def test_narrative_chunks_split_at_sentence_ends():
    short = narrative_chunks(IRI, "The pump failed. Crews responded.")
    assert [c.text for c in short] == ["The pump failed. Crews responded."]
    text = _sentences(12, words=10)  # 120 words
    chunks = narrative_chunks(IRI, text, max_words=50)
    assert len(chunks) == 3
    assert all(len(c.text.split()) <= 50 and c.text.endswith(".") for c in chunks)
    assert " ".join(c.text for c in chunks) == text  # nothing lost, nothing repeated
    assert all(c.kind == "narrative" and c.parent_iri == IRI for c in chunks)
    assert narrative_chunks(IRI, "   ") == []


def test_a_sentence_longer_than_the_limit_is_split_by_words():
    chunks = narrative_chunks(IRI, " ".join(["word"] * 120) + ".", max_words=50)
    assert [len(c.text.split()) for c in chunks] == [50, 50, 20]


def test_chunk_iris_are_stable():
    chunks = narrative_chunks(IRI, _sentences(12), max_words=50)
    assert [c.iri for c in chunks] == [f"{IRI}/narrative/{n}" for n in range(3)]
    assert [c.n for c in chunks] == [0, 1, 2]
    assert chunks == narrative_chunks(IRI, _sentences(12), max_words=50)
    assert IRI.endswith("/id/incident/hl/20100181")


def _facts() -> FactSet:
    def para(path: tuple[str, ...], text: str) -> Paragraph:
        return Paragraph(iri=paragraph_iri("195.402", list(path)), section_number="195.402", path=path,
                         label=f"({path[-1]})", text=text)

    return FactSet(sections=[
        Section(iri=section_iri("195.402"), number="195.402", part=195, title="Procedural manual.", text="Whole text.",
                paragraphs=[para(("c",), "(c) Maintenance."), para(("c", "3"), "(3) Abnormal operation."),
                            para(("d",), "   ")]),
        Section(iri=section_iri("195.5"), number="195.5", part=195, title="Conflicting.",
                text=_sentences(12)),
        Section(iri=section_iri("190.203"), number="190.203", part=190, title="Inspections.", stub=True)])


def test_rule_chunks_one_per_paragraph_and_none_for_stubs():
    chunks = rule_chunks(_facts())
    assert [c.iri for c in chunks[:2]] == [f"{section_iri('195.402')}/c/chunk/0",
                                           f"{section_iri('195.402')}/c/3/chunk/0"]
    assert [c.parent_iri for c in chunks[:2]] == [paragraph_iri("195.402", ["c"]), paragraph_iri("195.402", ["c", "3"])]
    assert chunks[2].iri == f"{section_iri('195.5')}/chunk/0" and chunks[2].parent_iri == section_iri("195.5")
    assert len(chunks) == 3  # the blank paragraph and the stub have none
    assert all(c.kind == "rule" for c in chunks)
    long = rule_chunks(_facts(), max_words=50)
    assert [c.iri for c in long if c.parent_iri == section_iri("195.5")] == [f"{section_iri('195.5')}/chunk/{n}"
                                                                           for n in range(3)]


def test_section_text_outside_the_paragraphs_is_chunked():
    lead = " ".join(["intro"] * 20) + "."
    para = Paragraph(iri=paragraph_iri("195.9", ["a"]), section_number="195.9", path=("a",), label="(a)",
                     text="(a) Paragraph body words here.")
    short = Paragraph(iri=paragraph_iri("195.8", ["a"]), section_number="195.8", path=("a",), label="(a)",
                      text="(a) Body.")
    facts = FactSet(sections=[
        Section(iri=section_iri("195.9"), number="195.9", part=195, title="T.",
                text=f"{lead}  (a) Paragraph body words here.", paragraphs=[para]),
        Section(iri=section_iri("195.8"), number="195.8", part=195, title="T.",
                text="Too few words. (a) Body.", paragraphs=[short])])
    chunks = rule_chunks(facts)
    extra = [c for c in chunks if c.parent_iri == section_iri("195.9")]
    assert [c.iri for c in extra] == [f"{section_iri('195.9')}/chunk/0"]
    assert extra[0].text == lead and "Paragraph" not in extra[0].text
    assert [c.iri for c in chunks if c.parent_iri == paragraph_iri("195.9", ["a"])] == [
        f"{section_iri('195.9')}/a/chunk/0"]
    assert not [c for c in chunks if c.parent_iri == section_iri("195.8")]  # under 15 words
    assert len({c.iri for c in chunks}) == len(chunks)


def _data_dir(tmp_path, tag: str):
    raw = tmp_path / "data" / "raw"
    for file, rows in (("hl", [hl_row("1", NARRATIVE="First made-up narrative."), hl_row("2", NARRATIVE=""),
                               hl_row("3", NARRATIVE="  Third one.  ", OPERATOR_ID="2")]),
                       ("gt", [gas_row("9", NARRATIVE="Gas made-up narrative.")])):
        path, sheet = config.INCIDENT_FILES[file]
        target = raw / path.relative_to(config.RAW_DIR)
        target.parent.mkdir(parents=True, exist_ok=True)
        write_incident_sheet(target.parent, sheet, rows)
    (tmp_path / "data" / "snapshot.json").write_text(json.dumps({"tag": tag, "sources": {}}))
    return raw


def test_narratives_are_read_from_a_scrubbed_snapshot(tmp_path):
    raw = _data_dir(tmp_path, "data-2026-11")
    assert read_narratives(raw) == {incident_iri("hl", "1"): "First made-up narrative.",
                                    incident_iri("hl", "3"): "Third one.",
                                    incident_iri("gt", "9"): "Gas made-up narrative."}
    assert set(read_narratives(raw, operators=[2])) == {incident_iri("hl", "3")}
    assert read_narratives(_data_dir(tmp_path / "later", "data-2027-01"))  # a later snapshot is fine too
    assert read_narratives(_data_dir(tmp_path / "prefixed", "fixtures-data-2026-11"))


@pytest.mark.parametrize("tag", ["data-2026-10", "data-2025-12", "bespoke", "x-12026-11"])
def test_narratives_are_refused_from_an_unscrubbed_snapshot(tmp_path, tag):
    raw = _data_dir(tmp_path, tag)
    with pytest.raises(UnscrubbedSnapshot) as failure:
        read_narratives(raw)
    assert tag in str(failure.value) and "made-up" not in str(failure.value)


def test_fixture_build_writes_chunks_and_stub_embeddings(tmp_path):
    result = build_slice(data_dir=FIXTURES, build_dir=tmp_path, operators=(11169, 31604), load_neo4j=False,
                         embedder=StubEmbedder())
    rows = [json.loads(line) for line in (result.out_dir / "chunks.jsonl").read_text().splitlines()]
    narrative = [r for r in rows if r["kind"] == "narrative"]
    assert {r["parent"] for r in narrative} == {i for i in read_narratives(FIXTURES / "raw", [11169, 31604])}
    assert len({r["parent"] for r in narrative}) == 136
    assert all(set(r) == {"iri", "kind", "parent", "n", "text"} for r in rows)
    assert len({r["iri"] for r in rows}) == len(rows) and any(r["kind"] == "rule" for r in rows)
    vectors = np.load(result.out_dir / "embeddings.npy")
    info = json.loads((result.out_dir / "embeddings.json").read_text())
    assert vectors.shape == (len(rows), info["dim"]) and info["rows"] == [r["iri"] for r in rows]
    assert info["model"] == "stub-embedder" and info["revision"]
    assert json.loads((result.out_dir / "build.json").read_text())["embedding"] == {
        "model": info["model"], "revision": info["revision"], "dim": info["dim"]}
    assert result.counts["narrative_chunks"] == len(narrative)


def test_a_build_without_the_model_skips_embeddings(tmp_path, monkeypatch):
    monkeypatch.setenv("PHMSA_KG_CACHE_DIR", str(tmp_path / "cache"))
    result = build_slice(data_dir=FIXTURES, build_dir=tmp_path / "build", operators=(11169, 31604), load_neo4j=False,
                         embedder="local")
    assert (result.out_dir / "chunks.jsonl").exists()
    assert not (result.out_dir / "embeddings.npy").exists() and not (result.out_dir / "embeddings.json").exists()
    assert result.embeddings_message == f"Embeddings skipped: no model at {tmp_path / 'cache' / 'models'}"
    assert json.loads((result.out_dir / "build.json").read_text())["embedding"] is None


@pytest.mark.data
def test_every_narrative_is_chunked(raw_dir):
    narratives = read_narratives(raw_dir)
    assert len(narratives) == 8028
    chunked = {c.parent_iri for text in narratives.items() for c in narrative_chunks(*text)}
    assert chunked == set(narratives)


def test_chunk_is_a_value():
    assert Chunk(iri="a", parent_iri="b", kind="rule", n=0, text="t") == Chunk("a", "b", "rule", 0, "t")
