"""Run the hosted copy: Neo4j and the page side by side. When one of them stops, stop the other and exit, so that the
host starts the container again.

The database password is made up on the container's first start and never leaves it: nothing outside needs it, because
Neo4j listens on 127.0.0.1 only.

A visitor waits for this start, so it runs one Java program, not three: it writes the password file that `neo4j-admin
dbms set-initial-password` would, and starts Neo4j with the command that `neo4j console --dry-run` gave at the build."""

import hashlib
import os
import secrets
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path

PASSWORD_FILE = Path.home() / ".graph-password"
AUTH_FILE = Path("/graph/dbms/auth.ini")
ROUNDS = 1024
PAGE_ONLY = ("ANTHROPIC_API_KEY", "IDENTITY_ENDPOINT", "IDENTITY_HEADER")  # what Neo4j has no use for


def auth_line(password: str, salt: bytes) -> str:
    digest = salt + password.encode()
    for _ in range(ROUNDS):
        digest = hashlib.sha256(digest).digest()
    return f"neo4j:SHA-256,{digest.hex()},{salt.hex()},{ROUNDS}:"


def graph_password() -> str:
    """The database password: made up on the first start, and the same after a restart."""
    if PASSWORD_FILE.exists():
        return PASSWORD_FILE.read_text()
    password = secrets.token_hex(24)
    AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
    for file, text in ((AUTH_FILE, auth_line(password, secrets.token_bytes(32))), (PASSWORD_FILE, password)):
        file.touch(mode=0o600)
        file.write_text(text)
    return password


def for_neo4j(environment: Mapping[str, str]) -> dict[str, str]:
    return {name: value for name, value in environment.items() if name not in PAGE_ONLY}


def main() -> int:
    home = Path(os.environ["NEO4J_HOME"])
    password = graph_password()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # the host asks the container to stop
    running = [subprocess.Popen(shlex.split((home / "start-command").read_text()), cwd=home, env=for_neo4j(os.environ))]
    try:
        running.append(subprocess.Popen([sys.executable, "deploy/serve.py"],
                                        env={**os.environ, "NEO4J_PASSWORD": password}))
        while all(process.poll() is None for process in running):
            time.sleep(1)
        print("The page or Neo4j stopped, so the container stops too.", file=sys.stderr)
        return 1
    finally:
        for process in running:
            process.terminate()
        for process in running:
            process.wait(timeout=20)


if __name__ == "__main__":
    raise SystemExit(main())
