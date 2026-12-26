.PHONY: install-pip install-uv up down logs test-unit lint migrate

PYTHON ?= python3.12
COMPOSE := docker compose --profile core

# Editable installation options (Python 3.12)
install-pip:
	$(PYTHON) -m venv .venv
	.venv/bin/pip install -e ./packages/careops_schemas -e ".[dev]"

install-uv:
	uv venv --python 3.12 .venv
	uv pip install --python .venv/bin/python -e ./packages/careops_schemas -e ".[dev]"

up:
	$(COMPOSE) up -d

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f

test-unit:
	pytest tests/unit

lint:
	ruff check .

migrate:
	@echo "Phase 0 placeholder: Alembic database migrations will be added in Phase 1."

