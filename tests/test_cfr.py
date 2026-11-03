import pytest

from phmsa_kg import config
from phmsa_kg.cfr.parse import parse_part, section_refs, stub_sections


def test_section_refs():
    t = "as required by § 195.452(h) and §§ 195.402 and 195.404(a), see § 195.573"
    assert section_refs(t, own="195.573") == {"195.452", "195.402", "195.404"}


@pytest.mark.parametrize(("text", "own", "expected"), [
    # a list that runs on past paragraph letters (195.589)
    ("records related to §§ 195.569, 195.573(a) and (b), and 195.579(b)(3) and (c) must be retained",
     "195.589", {"195.569", "195.573", "195.579"}),
    # a list separated by semicolons, as in the incorporation-by-reference sections (195.3)
    ("IBR approved for §§ 195.452(h); 195.587; 195.588(c).", "195.3", {"195.452", "195.587", "195.588"}),
    # one section sign for two numbers (195.446)
    ("accidents that must be reported pursuant to § 195.50 and 195.52 to determine", "195.446",
     {"195.50", "195.52"}),
    # no section sign at all (192.603, 192.923, 195.403)
    ("as provided in 49 CFR 190.206 or the relevant State procedures", "192.603", {"190.206"}),
    ("complies with the requirements in— (1) Section 192.925 and ASME B31.8S", "192.923", {"192.925"}),
    ("the emergency procedures established under 195.402 that relate", "195.403", {"195.402"}),
])
def test_section_refs_in_every_written_form(text, own, expected):
    assert section_refs(text, own) == expected


def test_section_refs_skip_measurements_and_standard_names():
    t = "outside diameter of 4 1/2 in (114.3 mm), not over 15 psig (103.4 kPa), under ASME B31.8 and API Std 1104"
    assert section_refs(t, own="195.112") == set()


@pytest.mark.data
def test_parse_part_195(raw_dir):
    secs = {s.number: s for s in parse_part(config.ECFR_DIR / "part-195.xml")}
    h = sorted(n for n, s in secs.items() if s.subpart == "H")
    assert len(h) == 22 and h[0] == "195.551" and h[-1] == "195.591"
    assert secs["195.573"].subpart_title == "Corrosion Control"
    assert {"195.3", "195.401", "195.402", "195.452", "195.571"} <= set(secs["195.573"].refers_to)
    assert secs["195.452"].title == "Pipeline integrity management in high consequence areas."
    assert not secs["195.452"].stub


@pytest.mark.data
def test_part_191_is_parsed(raw_dir):
    secs = {s.number: s for s in parse_part(config.ECFR_191_FILE)}
    assert len(secs) == 14 and {s.part for s in secs.values()} == {191}  # the live sections: 191.12 is reserved
    assert secs["191.5"].title == "Immediate notice of certain incidents." and secs["191.5"].refers_to == ["191.3"]
    assert secs["191.23"].subpart is None and not secs["191.23"].stub  # Part 191 has no subparts


@pytest.mark.data
def test_stub_sections(raw_dir):
    (s,) = stub_sections(["199.105"], config.TOC_FILE)
    assert s.stub and s.part == 199 and s.title == "Drug tests required." and s.text is None
