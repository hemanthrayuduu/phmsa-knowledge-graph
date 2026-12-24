"""Run the hosted copy: Neo4j and the page side by side. When one of them stops, stop the other and exit, so that the
host starts the container again.

The database password is made up on the container's first start and never leaves it: nothing outside needs it, because
Neo4j listens on 127.0.0.1 only."""

import os
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

NEO4J = Path(os.environ["NEO4J_HOME"]) / "bin"
PASSWORD_FILE = Path.home() / ".graph-password"
PAGE_ONLY = ("ANTHROPIC_API_KEY", "IDENTITY_ENDPOINT", "IDENTITY_HEADER")  # what Neo4j has no use for


def main() -> int:
    first = not PASSWORD_FILE.exists()
    password = secrets.token_hex(24) if first else PASSWORD_FILE.read_text()
    neo4j = {name: value for name, value in os.environ.items() if name not in PAGE_ONLY}
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # the host asks the container to stop
    running = [subprocess.Popen([sys.executable, "deploy/serve.py"], env={**os.environ, "NEO4J_PASSWORD": password})]
    try:
        if first:
            subprocess.run([NEO4J / "neo4j-admin", "dbms", "set-initial-password", password], check=True,
                           stdout=subprocess.DEVNULL, env=neo4j)
            PASSWORD_FILE.touch(mode=0o600)
            PASSWORD_FILE.write_text(password)
        running.append(subprocess.Popen([NEO4J / "neo4j", "console"], env=neo4j))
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
