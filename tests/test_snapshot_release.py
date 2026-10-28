from phmsa_kg.snapshot.release import release


def test_release_is_byte_for_byte_reproducible(tmp_path):
    (tmp_path / "raw/a").mkdir(parents=True)
    (tmp_path / "raw/a/x.txt").write_text("x")
    (tmp_path / "raw/b.txt").write_text("b")
    first = release(tmp_path, "t", {"s": {"as_of": "2026-11-01", "paths": ["raw/"]}}).read_bytes()
    assert release(tmp_path, "t", {"s": {"as_of": "2026-11-01", "paths": ["raw/"]}}).read_bytes() == first
    assert [line.split("  ")[1] for line in (tmp_path / "SHA256SUMS").read_text().splitlines()] == [
        "raw/a/x.txt", "raw/b.txt"]
