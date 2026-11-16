.PHONY: app setup neo4j-mcp lock typecheck test test-fast up down build verify demo-db slice ask

setup:
	python3.12 -m venv .venv && .venv/bin/pip install -r requirements.lock && .venv/bin/pip install --no-deps -e .

neo4j-mcp:  # the official Neo4j MCP server (a Go binary in a wheel) in its own venv; the only download besides the plugins, at setup
	python3.12 -m venv .venv-neo4j-mcp && .venv-neo4j-mcp/bin/pip install neo4j-mcp-server==2.1.1

app:  # the planner app at http://127.0.0.1:8501; saved investigations need no API key
	.venv/bin/phmsa-kg app

lock:
	rm -rf .venv-lock
	python3.12 -m venv .venv-lock
	.venv-lock/bin/pip install -e '.[dev,snapshot,agents,embed,app]'
	.venv-lock/bin/pip freeze --exclude-editable > requirements.lock
	rm -rf .venv-lock

typecheck:
	.venv/bin/mypy

test:
	.venv/bin/pytest -q -m "not llm"

test-fast:
	.venv/bin/pytest -q -m "not data and not neo4j and not graphdb and not llm"

up:  # GraphDB starts too, but only when its license key is present
	docker compose up -d neo4j
	@if [ -f secrets/graphdb.license ]; then docker compose --profile graphdb up -d graphdb; fi

down:
	docker compose down

build:
	.venv/bin/phmsa-kg build --all

verify:  # check the latest build's answers against the raw files, and Neo4j when it holds that build
	.venv/bin/phmsa-kg verify

demo-db:  # restore the demo database after the Neo4j tests clear it: the build, the backtest, the saved ranking, communities and look-alikes; then prune old builds
	.venv/bin/phmsa-kg build --all
	.venv/bin/phmsa-kg backtest
	.venv/bin/phmsa-kg rank --state TX --system hl --save
	.venv/bin/phmsa-kg communities --system hl --save
	.venv/bin/phmsa-kg communities --system gt --save
	.venv/bin/phmsa-kg lookalikes --save
	.venv/bin/phmsa-kg prune

slice:
	.venv/bin/phmsa-kg slice

ask:
	.venv/bin/phmsa-kg ask $(CQ)
