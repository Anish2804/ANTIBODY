.DEFAULT_GOAL := help
SHELL := bash
RUN := uv run --frozen
COMPOSE := docker compose -f infra/compose.yaml
-include .env
export

.PHONY: seed serve worker help doctor bootstrap up down migrate lint test test-fast test-model data experiment audit

help: ## List targets
	@grep -hE '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/' | column -ts $$'\t'

doctor: ## Read-only environment report
	@python3 scripts/doctor.py

bootstrap: ## Install the locked environment
	uv sync --frozen

up: ## Start PostgreSQL on loopback
	$(COMPOSE) up -d --wait

down: ## Stop containers and keep their data
	$(COMPOSE) stop

migrate: ## Apply pending migrations
	$(RUN) antibody migrate

lint: ## Formatting, lint and strict types
	$(RUN) ruff format --check . && $(RUN) ruff check . && $(RUN) mypy
	python3 scripts/rtm.py check

test-fast: ## Tests that need no language model
	$(RUN) pytest -q -m "not model" --ignore tests/test_ml.py

test-model: ## Gradient, training and real generation tests
	$(RUN) pytest -q tests/test_ml.py

test: ## Every test, model and service suites side by side
	@$(MAKE) --no-print-directory -j2 --output-sync=target test-fast test-model

seed: ## Load the demonstration tenant from a finished experiment
	$(RUN) antibody seed

serve: ## API on 127.0.0.1:8300 (loads the model)
	ANTIBODY_INSECURE_COOKIES=1 $(RUN) antibody serve

worker: ## Background worker (loads the model)
	$(RUN) antibody worker

data: ## Generate the research dataset
	$(RUN) antibody data

experiment: ## Run or resume the planned repair experiment
	$(RUN) antibody experiment

audit: ## Fail while any mandatory requirement is open
	python3 scripts/rtm.py audit
