.PHONY: install-pip install-uv up up-all down logs test-unit test-all lint migrate bind-telegram reset-demo demo-bearing-fault demo-sensor-drift

PYTHON ?= python3.12
COMPOSE := docker compose --profile core
COMPOSE_ALL := docker compose --profile core --profile robotics --profile obs

# Editable installation options (Python 3.12)
install-pip:
	$(PYTHON) -m venv .venv
	.venv/bin/pip install -e ./packages/careops_schemas -e ".[dev,ml]"

install-uv:
	uv venv --python 3.12 .venv
	uv pip install --python .venv/bin/python -e ./packages/careops_schemas -e ".[dev,ml]"

up:
	$(COMPOSE) up -d

up-all:
	$(COMPOSE_ALL) up -d --build --wait

down:
	$(COMPOSE_ALL) down

logs:
	$(COMPOSE) logs -f

test-unit:
	pytest tests/unit

test-all:
	pytest tests/unit tests/integration tests/e2e tests/chaos -v

lint:
	ruff check .

migrate:
	alembic upgrade head

bind-telegram:
	@test -n "$(TG_ID)" || (echo "Usage: make bind-telegram TG_ID=<numeric_id>" && exit 1)
	docker exec careops-db sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -c "UPDATE users SET telegram_user_id = $(TG_ID) WHERE username = '\''eng_anita'\'';"'

reset-demo:
	python scripts/reset_demo.py

demo-bearing-fault:
	python scripts/demo_bearing_fault.py

demo-sensor-drift:
	python scripts/demo_sensor_drift.py
