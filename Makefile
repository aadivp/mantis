# Shortcuts. Run `make help` to list them.
.PHONY: help setup test lint ingest index api web up down

help:
	@grep -E '^[a-z]+:.*##' Makefile | sed 's/:.*##/ —/'

setup: ## create a Python virtualenv and install everything
	python3 -m venv .venv && .venv/bin/pip install -e "./backend[dev]"
	cd web && npm install

test: ## run backend tests
	cd backend && ../.venv/bin/pytest -q

lint: ## lint backend code
	cd backend && ../.venv/bin/ruff check .

ingest: ## ingest hospitals from config/hospitals.yaml into ./data (no Docker needed)
	.venv/bin/mantis-ingest run

index: ## build the pgvector index (billing codes + savings knowledge) for the bill checker
	.venv/bin/mantis-ingest index

api: ## run the API with auto-reload on :8000
	.venv/bin/uvicorn mantis.api.main:app --reload --app-dir backend

web: ## run the website with hot reload on :3000
	cd web && npm run dev

up: ## run everything in Docker (postgres, api, web), then load data
	docker compose up --build -d
	docker compose run --rm ingest
	docker compose run --rm ingest mantis-ingest index

down: ## stop Docker services
	docker compose down
