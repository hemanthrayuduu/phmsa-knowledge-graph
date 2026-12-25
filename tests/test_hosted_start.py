"""How the hosted copy starts: the password file it writes, and what Neo4j is given."""

import importlib.util
import stat
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "deploy" / "start.py"


@pytest.fixture
def start(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("hosted_start", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "PASSWORD_FILE", tmp_path / "home" / ".graph-password")
    monkeypatch.setattr(module, "AUTH_FILE", tmp_path / "graph" / "dbms" / "auth.ini")
    (tmp_path / "home").mkdir()
    return module


def test_the_password_line_is_the_one_neo4j_admin_writes(start):
    # `neo4j-admin dbms set-initial-password test-only-password` of Neo4j 5.26 wrote this line.
    salt = "8ee2ffe0717428bacdf1e0c5a31694024b758db1e04d1ac58033a0966e5d2c8f"
    assert start.auth_line("test-only-password", bytes.fromhex(salt)) == (
        f"neo4j:SHA-256,8f75c916f1bd30c53489fd79b9d78e61b0e802f0fd54b1c3ac4757350d5c80d2,{salt},1024:")


def test_the_password_is_made_up_once_and_only_its_hash_reaches_neo4j(start):
    password = start.graph_password()
    assert len(password) == 48 and password not in start.AUTH_FILE.read_text()
    assert start.AUTH_FILE.read_text().startswith("neo4j:SHA-256,")
    for file in (start.AUTH_FILE, start.PASSWORD_FILE):
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
    written = start.AUTH_FILE.read_text()
    assert start.graph_password() == password and start.AUTH_FILE.read_text() == written  # a restart keeps it


def test_neo4j_is_given_neither_the_key_nor_the_apps_identity(start):
    given = start.for_neo4j({"PATH": "/bin", "ANTHROPIC_API_KEY": "k", "IDENTITY_ENDPOINT": "e", "IDENTITY_HEADER": "h"})
    assert given == {"PATH": "/bin"}
