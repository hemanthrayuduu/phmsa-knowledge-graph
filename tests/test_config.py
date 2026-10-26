from phmsa_kg import config


def test_iri_base_and_slice():
    assert config.ONT == "https://hemanthrayuduu.github.io/phmsa-knowledge-graph/ontology#"
    assert config.ID == "https://hemanthrayuduu.github.io/phmsa-knowledge-graph/id/"
    assert config.SLICE_OPERATORS == (11169, 30829, 1845, 12470)
