.PHONY: setup test up down slice ask

setup:
	python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev]' && .venv/bin/pip freeze --exclude-editable > requirements.lock

test:
	.venv/bin/pytest -q

up:
	docker compose up -d neo4j

down:
	docker compose down

slice:
	.venv/bin/phmsa-kg slice

ask:
	.venv/bin/phmsa-kg ask $(CQ)
