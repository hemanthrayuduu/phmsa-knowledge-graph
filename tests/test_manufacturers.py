from datetime import date

import pandas as pd
import pytest
import yaml
from conftest import hl_row, write_incident_sheet
from test_rates import incident

from phmsa_kg import config
from phmsa_kg.analytics.rates import manufacturer_counts
from phmsa_kg.ask import ask_neo4j_cq4_manufacturer
from phmsa_kg.facts.models import FactSet, Manufacturer
from phmsa_kg.ids import manufacturer_iri
from phmsa_kg.ingest.incidents import read_incidents
from phmsa_kg.ingest.manufacturers import draft_lookup, normalize_manufacturer, read_lookup
from phmsa_kg.load.neo4j_loader import load, to_rows


def test_manufacturer_spellings_normalize():
    assert {normalize_manufacturer(s) for s in ["U.S. Steel", "US STEEL CORP", "United States Steel Corporation"]} == {"US STEEL"}
    assert normalize_manufacturer("UNKNOWN") == normalize_manufacturer("N/A") == ""
    assert normalize_manufacturer("  Acme  Pipe, Inc.") == "ACME PIPE"
    assert normalize_manufacturer("Not Known") == normalize_manufacturer("na") == normalize_manufacturer("UNK") == ""


def test_the_draft_lookup_is_sorted_and_round_trips(tmp_path):
    rows = draft_lookup(["US STEEL CORP", "U.S. Steel", "UNKNOWN", "US STEEL CORP"])
    assert rows == [("U.S. Steel", "US STEEL"), ("UNKNOWN", ""), ("US STEEL CORP", "US STEEL")]
    path = tmp_path / "manufacturers.csv"
    path.write_text("# draft: reviewed by the maintainer at release (spec 6.4)\nspelling,name\n"
                    + "".join(f'"{spelling}","{name}"\n' for spelling, name in rows))
    assert read_lookup(path) == dict(rows)


def test_the_reader_keeps_the_manufacturer_as_written(tmp_path):
    path = write_incident_sheet(tmp_path, "hl2010toPresent", [hl_row("1", PIPE_MANUFACTURER="  U.S. Steel "), hl_row("2")])
    one, two = read_incidents(path, "hl")[0]
    assert (one.manufacturer_as_written, two.manufacturer_as_written) == ("U.S. Steel", None)


@pytest.mark.data
def test_lookup_covers_every_spelling(raw_dir):
    spellings = {i.manufacturer_as_written for file in ("hl", "gt")
                 for i in read_incidents(config.INCIDENT_FILES[file][0], file)[0] if i.manufacturer_as_written}
    assert len(spellings) == 339
    assert spellings <= set(read_lookup(config.ROOT / "data/lookups/manufacturers.csv"))


def manufacturer_facts() -> FactSet:
    def named(report: str, name: str | None, **kwargs):
        return incident(report, date(2015, 6, 1), 1990, **kwargs).model_copy(
            update={"manufacturer_iri": manufacturer_iri(name) if name else None})

    return FactSet(
        manufacturers=[Manufacturer(iri=manufacturer_iri(n), name=n, spellings=[n]) for n in ("US STEEL", "ACME PIPE")],
        incidents=[named("1", "US STEEL"), named("2", "US STEEL"), named("3", "ACME PIPE"), named("4", None),
                   named("5", "US STEEL", state="MI"), named("6", "US STEEL", system="gt"),
                   named("7", "ACME PIPE", line_pipe=False),  # not line pipe: nowhere
                   ])


def test_cq4_by_manufacturer_counts_and_shares():
    facts = manufacturer_facts()
    frame = manufacturer_counts(facts, "hl")
    assert frame.to_dict("records") == [{"manufacturer": "US STEEL", "incidents": 3, "share": 0.75},
                                        {"manufacturer": "ACME PIPE", "incidents": 1, "share": 0.25}]
    assert manufacturer_counts(facts, "hl", state="MI").to_dict("records") == [
        {"manufacturer": "US STEEL", "incidents": 1, "share": 1.0}]
    assert manufacturer_counts(facts, "gt").to_dict("records") == [
        {"manufacturer": "US STEEL", "incidents": 1, "share": 1.0}]


@pytest.mark.neo4j
def test_cq4_manufacturer_cypher_matches_python(neo4j_driver):
    facts = manufacturer_facts()
    mapping = yaml.safe_load(config.MAPPING_FILE.read_text())
    nodes, rels = to_rows(facts, {}, mapping)
    load(nodes, rels, neo4j_driver, mapping)
    for system, state in (("hl", None), ("hl", "MI"), ("gt", None)):
        found = pd.DataFrame(ask_neo4j_cq4_manufacturer(neo4j_driver, system, state))
        pd.testing.assert_frame_equal(found, manufacturer_counts(facts, system, state), check_exact=False)


def test_the_build_links_spellings_through_the_lookup_and_lists_the_missing_ones():
    from phmsa_kg.build import link_manufacturers

    def written(report: str, spelling: str | None):
        return incident(report, date(2015, 6, 1), 1990).model_copy(update={"manufacturer_as_written": spelling})

    incidents = [written("1", "U.S. Steel"), written("2", "US STEEL CORP"), written("3", "UNKNOWN"),
                 written("4", "New Maker"), written("5", "New Maker"), written("6", None)]
    lookup = {"U.S. Steel": "US STEEL", "US STEEL CORP": "US STEEL", "UNKNOWN": ""}
    quarantine: list[str] = []
    (steel,) = link_manufacturers(incidents, lookup, quarantine)
    assert (steel.name, steel.spellings) == ("US STEEL", ["U.S. Steel", "US STEEL CORP"])
    assert [i.manufacturer_iri for i in incidents] == [steel.iri, steel.iri, None, None, None, None]
    assert quarantine == ["manufacturer spelling not in the lookup: 'New Maker'"]  # once, and the build goes on


def test_non_names_mean_no_manufacturer():
    for spelling in ["NOT AVAILABLE", "Not available at this time", "UKNOWN", "UNKOWN", "UNKNOW", "UNKONWN", "UNKWON",
                     "TBD", "T.B.D.", "UNDETERMINED", "UNSPECIFIED", "UNK YR UNK", "Unknown at present time",
                     "NOT KNOWN AT THE TIME OF REPORT", "Not known due to age", "THIS INFORMATION IS UNKNOWN",
                     "MULTIPLE UNKNOWN EXACTLY WHICH ONE", "UNKNOWN YEAR OF MANUFACTURE IS ESTIMATE"]:
        assert normalize_manufacturer(spelling) == "", spelling
    assert normalize_manufacturer("NATIONAL TUBE") == "NATIONAL TUBE"  # a real name that starts like a non-name


def test_two_names_with_one_slug_are_refused():
    from phmsa_kg.build import link_manufacturers

    incidents = [incident("1", date(2015, 6, 1), 1990).model_copy(update={"manufacturer_as_written": spelling})
                 for spelling in ("A.B Pipe", "A B Pipe")]
    with pytest.raises(ValueError, match="A\\.B PIPE.*A B PIPE|A B PIPE.*A\\.B PIPE"):
        link_manufacturers(incidents, {"A.B Pipe": "A.B PIPE", "A B Pipe": "A B PIPE"})
