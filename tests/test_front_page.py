"""The short address: a small page on GitHub Pages that opens the hosted planner."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "deploy" / "pages"
SHORT_ADDRESS = "https://hemanthrayuduu.github.io/phmsa-knowledge-graph/"


def test_the_page_and_its_link_open_the_same_app():
    html = (PAGES / "index.html").read_text(encoding="utf-8")
    forward = re.findall(r'<meta http-equiv="refresh" content="0; url=([^"]+)">', html)
    link = re.findall(r'<a href="([^"]+)">Open the planner</a>', html)
    assert len(forward) == 1
    assert forward == link
    assert re.fullmatch(r"https://phmsa-planner\.[a-z0-9.-]+\.azurecontainerapps\.io/", forward[0])


def test_the_page_loads_only_files_published_with_it():
    html = (PAGES / "index.html").read_text(encoding="utf-8")
    loaded = re.findall(r'(?:src="|url\("|<link [^>]*href=")([^"]+)"', html)
    assert loaded
    assert [name for name in loaded if not (PAGES / name).is_file()] == []


def test_the_readme_gives_the_short_address():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"[Try the live planner]({SHORT_ADDRESS})" in readme
    assert "azurecontainerapps.io" not in readme
