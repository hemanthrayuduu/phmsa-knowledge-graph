from phmsa_kg import config
from phmsa_kg.ask import ask, latest_graph
from phmsa_kg.build import build_slice
from phmsa_kg.verify import verify_build

FIXTURES = config.ROOT / "tests/fixtures/data"  # operators 11169 and 31604, written by `phmsa-kg snapshot fixtures`


def _numeric(number: str | None) -> tuple[int, ...]:
    return () if number is None else tuple(int(n) for n in number.split("."))


def test_fixture_build_passes_every_check(tmp_path):
    # The fixtures name their operators: a build of every operator is gated against the full data's join rates.
    result = build_slice(data_dir=FIXTURES, build_dir=tmp_path, operators=(11169, 31604), load_neo4j=False)
    checks = verify_build(result.out_dir, FIXTURES / "raw")
    assert all(c.passed for c in checks), "\n".join(c.detail for c in checks)
    reasons = ask("cq2", latest_graph(tmp_path, names=["phmsa-incidents", "derived"]), incident="hl/20100181")
    assert {r["reason"] for r in reasons} == {"at least 50 barrels of another liquid",
                                              "cost of at least $50,000 in 1984 dollars"}
    cq1 = [(row["number"], row["refers_to"]) for row in ask("cq1", latest_graph(tmp_path, names=["ecfr"]))]
    assert cq1 == sorted(cq1, key=lambda pair: (_numeric(pair[0]), _numeric(pair[1])))  # 195.5 before 195.401


def test_fixtures_refuse_a_filled_contact_column(tmp_path):
    import pytest
    from conftest import hl_row, write_incident_sheet

    from phmsa_kg.ingest.incidents import ContactDetailsPresent
    from phmsa_kg.snapshot.fixtures import copy_workbook

    source = write_incident_sheet(tmp_path, "hl2010toPresent",
                                  [hl_row("1", OPERATOR_ID="11169"), hl_row("2", OPERATOR_ID="11169",
                                                                            PREPARER_TELEPHONE="5550100")])
    target = tmp_path / "out" / "hl.xlsx"
    with pytest.raises(ContactDetailsPresent) as failure:
        copy_workbook(source, target, ["hl2010toPresent"], {11169})
    assert failure.value.columns == ["hl2010toPresent.xlsx hl2010toPresent PREPARER_TELEPHONE"]
    assert not target.exists()  # nothing is written
    copy_workbook(source, target, ["hl2010toPresent"], {99999})  # a row nobody copies is no refusal
    assert target.exists()
