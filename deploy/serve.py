"""Serve the hosted page once Neo4j answers. Its libraries load while Neo4j starts, not on the first visit, and the page
answers no health check before both are ready."""

import socket
import sys
import time

from streamlit.web import cli

import phmsa_kg.agents.orchestrator  # noqa: F401  loads everything the page uses

WAIT = 180  # seconds
OPTIONS = ["--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true",
           "--browser.serverAddress=localhost",  # otherwise Streamlit asks an outside service for this machine's address
           "--browser.gatherUsageStats=false", "--server.fileWatcherType=none", "--client.toolbarMode=viewer",
           "--client.showErrorDetails=none"]


def wait_for_neo4j() -> None:
    stop = time.monotonic() + WAIT
    while True:
        try:
            socket.create_connection(("127.0.0.1", 7687), timeout=2).close()
            return
        except OSError:
            if time.monotonic() > stop:
                raise SystemExit(f"Neo4j didn't answer in {WAIT} seconds.") from None
            time.sleep(0.5)


if __name__ == "__main__":
    wait_for_neo4j()
    sys.argv = ["streamlit", "run", "src/phmsa_kg/app/planner.py", *OPTIONS]
    sys.exit(cli.main())
