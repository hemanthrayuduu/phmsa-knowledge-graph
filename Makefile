.PHONY: setup lock typecheck test test-fast up down build slice ask

setup:
	python3.12 -m venv .venv && .venv/bin/pip install -r requirements.lock && .venv/bin/pip install --no-deps -e .

lock:
	rm -rf .venv-lock
	python3.12 -m venv .venv-lock
	.venv-lock/bin/pip install -e '.[dev,snapshot,agents]'
	.venv-lock/bin/pip freeze --exclude-editable > requirements.lock
	rm -rf .venv-lock

typecheck:
	.venv/bin/mypy

test:
	.venv/bin/pytest -q -m "not llm"

test-fast:
	.venv/bin/pytest -q -m "not data and not neo4j and not graphdb and not llm"

up:
	docker compose up -d neo4j

down:
	docker compose down

build:
	.venv/bin/phmsa-kg build --all

slice:
	.venv/bin/phmsa-kg slice

ask:
	.venv/bin/phmsa-kg ask $(CQ)
