from datetime import date

import pytest

from phmsa_kg import config
from phmsa_kg.cfr.versions import amendment_dates, read_versions, version_in_force
from phmsa_kg.facts.models import AllegedViolation, Case, Paragraph, Section, SectionVersion
from phmsa_kg.ids import case_iri, operator_iri, paragraph_iri, section_iri, version_iri, violation_iri
from phmsa_kg.ingest.enforcement import link_citations


def _v(start, end=None, removed=False):
    return SectionVersion(iri=version_iri("195.999", start), section_number="195.999", in_force_from=start,
                          in_force_until=end, substantive=True, removed=removed, text="t")


def test_version_edges():
    versions = [_v(date(2016, 12, 19), date(2019, 10, 1)), _v(date(2019, 10, 1), date(2022, 5, 24)),
                _v(date(2022, 5, 24), removed=True)]
    amended = [date(2001, 12, 27), date(2015, 1, 5)]

    def pick(day):
        return version_in_force(day, versions, amended)

    assert pick(date(2018, 3, 1)) == versions[0].iri and pick(date(2020, 1, 1)) == versions[1].iri
    assert pick(date(2023, 1, 1)) is None  # removed since
    assert pick(date(2016, 6, 1)) == versions[0].iri  # before the history, unchanged since
    assert pick(date(2015, 6, 1)) is None  # a rule published five months earlier may not have taken effect yet
    assert pick(date(2014, 1, 1)) is None  # before the history, amended in 2015
    late = [_v(date(2020, 6, 1))]
    assert version_in_force(date(2019, 1, 1), late, []) is None  # the case is older than the section


def test_each_citation_gets_its_paragraph_and_version():
    section = Section(iri=section_iri("195.999"), number="195.999", part=195, title="T", paragraphs=[
        Paragraph(iri=paragraph_iri("195.999", ["a"]), section_number="195.999", path=("a",), label="(a)", text="t")])
    versions = [_v(date(2016, 12, 19), date(2019, 10, 1)), _v(date(2019, 10, 1))]

    def violation(citation):
        return AllegedViolation(iri=violation_iri("1", citation), case_iri=case_iri("1"), citation=citation,
                                section_number=citation[:7] if citation[0].isdigit() else None, paragraph=None,
                                category_iri=None)

    cited = [violation("195.999(a)(1)"), violation("49 U.S.C. 60118"), violation("199.105")]
    case = Case(iri=case_iri("1"), cpf="1", operator_iri=operator_iri(1), case_type="NOPV", opened=date(2020, 1, 1),
                violations=cited)
    link_citations([case], [section], versions)
    assert (cited[0].paragraph_iri, cited[0].paragraph_exact) == (paragraph_iri("195.999", ["a"]), False)
    assert cited[0].version_iri == versions[1].iri and not cited[0].wording_may_differ
    assert cited[1].version_iri is None and not cited[1].wording_may_differ
    assert cited[2].version_iri is None and not cited[2].wording_may_differ  # Part 199 has no versions held


def test_a_missing_amendment_record_or_a_first_removal_gives_no_version():
    versions = [_v(date(2016, 12, 19))]
    assert version_in_force(date(2010, 1, 1), versions, None) is None  # no record: unknown, not "never amended"
    assert version_in_force(date(2010, 1, 1), versions, []) == versions[0].iri
    assert version_in_force(date(2010, 1, 1), [_v(date(2016, 12, 19), removed=True)], []) is None


def test_a_pre_2017_case_citing_a_section_without_current_text():
    section = Section(iri=section_iri("195.999"), number="195.999", part=195, title="T")
    gone = [_v(date(2016, 12, 19))]  # a section since removed: no current section, so no amendment record
    violation = AllegedViolation(iri=violation_iri("1", "195.999"), case_iri=case_iri("1"), citation="195.999",
                                 section_number="195.999", paragraph=None, category_iri=None)
    case = Case(iri=case_iri("1"), cpf="1", operator_iri=operator_iri(1), case_type="NOPV", opened=date(2010, 1, 1),
                violations=[violation])
    link_citations([case], [], gone)
    assert violation.version_iri is None and violation.wording_may_differ
    link_citations([case], [section], gone)  # with a record saying it was never amended, the link is safe
    assert violation.version_iri == gone[0].iri and not violation.wording_may_differ


def test_amendment_dates():
    cita = "[Amdt. 195-22, 46 FR 38360, July 27, 1981, as amended by Amdt. 195-102, 81 FR 7246, Jan. 25, 2016]"
    assert amendment_dates(cita) == [date(1981, 7, 27), date(2016, 1, 25)]


@pytest.mark.data
def test_real_versions(raw_dir):
    versions = {part: read_versions(part) for part in ("191", "192", "195")}
    assert {part: len(v) for part, v in versions.items()} == {"191": 91, "192": 730, "195": 342}
    assert len([v for v in versions["195"] if v.section_number == "195.452"]) == 11
    # the eCFR's own files lack a section on a date it lists: 195.591 was a placeholder in the early 2017 wording
    assert [(v.section_number, v.in_force_from) for v in versions["195"] if not v.removed and not v.text] == [
        ("195.591", date(2017, 1, 23))]
    assert next(v for v in versions["195"] if v.section_number == "195.415" and not v.removed).text.endswith("[Reserved]")


def test_a_partial_amendment_record_gives_no_version_before_the_history():
    versions = [_v(date(2016, 12, 19))]

    def section(complete):
        return Section(iri=section_iri("195.999"), number="195.999", part=195, title="T",
                       amended=[date(2000, 12, 1)], amendments_complete=complete)

    def version_for(complete):
        case = Case(iri=case_iri("1"), cpf="1", operator_iri="o", case_type="NOPV", opened=date(2005, 3, 1),
                    violations=[AllegedViolation(iri=violation_iri("1", "195.999"), case_iri=case_iri("1"),
                                                 citation="195.999", section_number="195.999", paragraph=None,
                                                 category_iri=None)])
        link_citations([case], [section(complete)], versions)
        return case.violations[0]

    assert version_for(True).version_iri == versions[0].iri  # the notes list every amendment: unchanged since 2000
    partial = version_for(False)  # "see the List of CFR Sections Affected": later amendments aren't listed
    assert partial.version_iri is None and partial.wording_may_differ


@pytest.mark.data
def test_sections_whose_notes_point_to_the_list_of_sections_affected():
    from phmsa_kg.cfr.parse import parse_part

    partial = {s.number for path in (config.ECFR_DIR / "part-192.xml", config.ECFR_DIR / "part-195.xml")
               for s in parse_part(path) if not s.amendments_complete}
    assert partial == {"192.3", "192.619", "192.625", "195.1", "195.2", "195.452"}
