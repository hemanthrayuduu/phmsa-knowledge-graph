import zipfile

from phmsa_kg.snapshot.release import release


def test_release_is_byte_for_byte_reproducible(tmp_path):
    (tmp_path / "raw/a").mkdir(parents=True)
    (tmp_path / "raw/a/x.txt").write_text("x")
    (tmp_path / "raw/b.txt").write_text("b")
    first = release(tmp_path, "t", {"s": {"as_of": "2026-11-01", "paths": ["raw/"]}}).read_bytes()
    assert release(tmp_path, "t", {"s": {"as_of": "2026-11-01", "paths": ["raw/"]}}).read_bytes() == first
    assert [line.split("  ")[1] for line in (tmp_path / "SHA256SUMS").read_text().splitlines()] == [
        "raw/a/x.txt", "raw/b.txt"]


def test_the_zip_holds_exactly_the_files_sha256sums_lists_and_no_stray_file(tmp_path):
    (tmp_path / "raw/a").mkdir(parents=True)
    (tmp_path / "raw/a/x.txt").write_text("x")
    (tmp_path / "raw/.DS_Store").write_text("junk")
    (tmp_path / "raw/a/.hidden").write_text("junk")
    (tmp_path / "raw/a/y.csv.part").write_text("half a download")
    (tmp_path / "SHA256SUMS").write_text("stale")  # outside raw/: never in the zip

    archive = release(tmp_path, "t", {})

    listed = [line.split("  ")[1] for line in (tmp_path / "SHA256SUMS").read_text().splitlines()]
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.namelist() == listed == ["raw/a/x.txt"]
