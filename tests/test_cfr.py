import pytest

from phmsa_kg import config
from phmsa_kg.cfr.parse import parse_part, section_refs, stub_sections


def test_section_refs():
    t = "as required by § 195.452(h) and §§ 195.402 and 195.404(a), see § 195.573"
    assert section_refs(t, own="195.573") == {"195.452", "195.402", "195.404"}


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
def test_stub_sections(raw_dir):
    (s,) = stub_sections(["199.105"], config.TOC_FILE)
    assert s.stub and s.part == 199 and s.title == "Drug tests required." and s.text is None
