import ast

import pytest

from phmsa_kg import config
from phmsa_kg.ask import QUESTION_GRAPHS, ask, latest_graph
from phmsa_kg.verify import verify_build


def test_verify_imports_nothing_from_the_pipeline():
    tree = ast.parse((config.ROOT / "src/phmsa_kg/verify.py").read_text())
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert {m for m in imported if m and m.startswith("phmsa_kg")} <= {"phmsa_kg", "phmsa_kg.config"}


@pytest.mark.data
def test_answers_at_full_scale(everything):
    builds = everything.out_dir.parent
    cq2 = ask("cq2", latest_graph(builds, names=QUESTION_GRAPHS["cq2"]), incident="gt/20100070")
    assert {r["reason"] for r in cq2} == {"fatality or injury", "cost of at least $50,000 in 1984 dollars"}
    assert cq2[0]["phmsa_flag"] is True
    cq3 = ask("cq3", latest_graph(builds, names=["phmsa-incidents", "phmsa-enforcement", "ecfr", "vocabularies"]))
    assert [(r["number"], r["count"]) for r in cq3[:5]] == [("195.452", 13), ("195.402", 9), ("195.446", 8),
                                                            ("191.5", 6), ("195.583", 5)]
    checks = verify_build(everything.out_dir, config.RAW_DIR)
    assert all(c.passed for c in checks), "\n".join(c.detail for c in checks)


def test_checks_fail_on_nothing_to_compare():
    import pandas as pd
    from rdflib import Graph

    from phmsa_kg.verify import check_significance

    empty = pd.DataFrame(columns=["iri", "SIGNIFICANT"])
    assert not check_significance(Graph(), empty).passed  # 0 of 0 is no evidence


def test_cq3_from_raw_sets_aside_a_case_the_build_sets_aside(tmp_path, monkeypatch):
    import pandas as pd

    from phmsa_kg import verify

    columns = ["CPF_Number", "Operator_ID", "Opened_Date", "Closed_Date", "Final_Order_Date", "Proposed_Penalties",
               "Assessed_Penalties", "Report_Number", "Cited_Regulations"]
    report = "Hazardous Liquid - 20100001"
    rows = [["1", "7", "01/05/15", "", "", "", "", report, "195.452"],
            ["2", "7", "not a date", "", "", "", "", report, "195.452"],  # the build sets this case aside
            ["3", "7", "01/05/15", "13/45/15", "", "", "", report, "195.452"],
            ["4", "7", "01/05/15", "", "", "lots", "", report, "195.452"]]
    path = tmp_path / "cases.tsv"
    pd.DataFrame(rows, columns=columns).to_csv(path, sep="\t", index=False)
    monkeypatch.setattr(verify, "_raw", lambda raw_dir, name: path)
    monkeypatch.setattr(verify, "known_sections", lambda raw_dir: {"195.452"})
    incidents = pd.DataFrame({"iri": [verify.INCIDENT + "hl/20100001"], "CAUSE": [verify.CORROSION_CAUSE]})
    assert verify.cq3_from_raw(tmp_path, incidents, None) == [("195.452", 1)]
