.DEFAULT_GOAL := help
SVC := services/agent-services

help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | \
	  awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

setup: ## Create the virtualenv and install dependencies
	cd $(SVC) && python3 -m venv .venv && .venv/bin/pip install -q --upgrade pip && \
	  .venv/bin/pip install -e ".[dev]"

test: ## Run the test suite (needs Postgres on TEST_DATABASE_URL)
	cd $(SVC) && .venv/bin/python -m pytest -q

lint: ## Lint and format-check
	cd $(SVC) && .venv/bin/ruff check app tests && .venv/bin/ruff format --check app tests

fmt: ## Auto-format
	cd $(SVC) && .venv/bin/ruff format app tests && .venv/bin/ruff check --fix app tests

up: ## Start the full local stack
	docker compose up -d --build

down: ## Stop the stack
	docker compose down

logs: ## Tail the service logs
	docker compose logs -f agent-services

schema: ## Create tables in the running database
	cd $(SVC) && .venv/bin/python -c "from app.db import Base, engine; import app.models; Base.metadata.create_all(engine)"

workflows: ## Validate every n8n workflow JSON
	@for f in n8n/workflows/*.json; do \
	  python3 -c "import json,sys; d=json.load(open('$$f')); \
	    names={n['name'] for n in d['nodes']}; \
	    bad=[t['node'] for v in d['connections'].values() for o in v['main'] for t in o if t['node'] not in names]; \
	    sys.exit(f'$$f has dangling connections: {bad}') if bad else print('ok  $$f')"; \
	done

terraform: ## Validate the Terraform reference graph (no CLI needed)
	python3 scripts/validate_terraform.py infra/terraform

check: lint test workflows terraform ## Everything CI runs

.PHONY: help setup test lint fmt up down logs schema workflows terraform check
