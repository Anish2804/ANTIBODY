.DEFAULT_GOAL := help
SHELL := bash
RUN := uv run --frozen
COMPOSE := docker compose -f infra/compose.yaml
-include .env
export

# Checks defined once in scripts/phase.py. The ones that also exist as targets below are left out.
CHECKS := inventory test-domain test-db test-jobs data-check test-assistant test-feedback test-replay test-triage injection-check retrieval-eval attribution-check test-patches test-training test-gates recovery test-ui demo-check benchmark release-check verify-docs

.PHONY: $(CHECKS) audit-packages backup check-connection certificates credentials models lighthouse staging train evaluate confirm measure pooled site check-site compare-site phase verify qualify reproduce soak e2e image app security test-rollout test-service test-lab test-alerts coverage monitoring report track drill offsite legacy-audit demo reference check-reference check-evidence scan-image expire seed serve worker help doctor bootstrap up down migrate lint test test-fast test-model data experiment audit

help: ## List targets
	@grep -hE '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/' | column -ts $$'\t'

doctor: ## Read-only environment report
	@python3 scripts/doctor.py

bootstrap: ## Install the locked environment
	uv sync --frozen

models: ## Download the pinned language model and encoder (360 MB) to the directories in .env
	$(RUN) python scripts/models.py

up: certificates ## Start PostgreSQL on loopback
	$(COMPOSE) up -d --wait

certificates: ## Local certificates for the database connection, renewed a month before they end
	@python3 scripts/certificates.py

credentials: ## Database logins for the API and the worker that end after 12 hours
	@$(RUN) antibody credentials

down: ## Stop containers and keep their data
	$(COMPOSE) --profile app --profile observability stop

migrate: ## Apply pending migrations
	$(RUN) antibody migrate

lint: ## Formatting, lint and strict types
	$(RUN) ruff format --check . && $(RUN) ruff check . && $(RUN) mypy
	python3 scripts/rtm.py check

reference: ## Regenerate docs/reference.md from the code (needs `up`)
	$(RUN) python scripts/reference.py
	$(RUN) python scripts/client_types.py

check-evidence: ## Recompute every verdict and checksum; fail if a committed one differs
	$(RUN) --no-default-groups python scripts/acceptance.py > /dev/null || test $$? -eq 3
	git diff --exit-code --stat -- evidence
	python3 scripts/check_docs.py

check-reference: ## Fail if docs/reference.md no longer matches the code (needs `up`)
	$(RUN) python scripts/reference.py --check
	$(RUN) python scripts/client_types.py --check

# Independent parts of the suites that need no language model. Each creates its own database.
ROLLOUT := release or rolls_back or recovery or regressi

test-rollout:
	$(RUN) pytest -q tests/test_api.py -k "$(ROLLOUT)"

test-service:
	$(RUN) pytest -q -m "not model" --ignore tests/test_ml.py --ignore-glob "tests/test_lab_*" \
		--ignore tests/test_workbench.py --ignore tests/test_data_loading.py -k "not (test_api and ($(ROLLOUT)))"

test-lab: ## General engine, its command and its workspace
	$(RUN) pytest -q -m "not model" tests/test_workbench.py tests/test_data_loading.py tests/test_lab_command.py tests/test_lab_api.py

test-fast: ## Tests that need no language model
	@$(MAKE) --no-print-directory -j2 --output-sync=target test-rollout test-service test-lab

# Each suite writes its own file, because they run side by side.
SUITES := test-rollout test-service test-lab test-model
$(foreach suite,$(SUITES),$(eval $(suite): export COVERAGE_FILE = .coverage.$(suite)))

coverage: ## Lines and branches reached by all tests; fails below 90%
	rm -f $(SUITES:%=.coverage.%)
	@PYTEST_ADDOPTS="--cov=antibody --cov-branch --cov-append --cov-report=" \
		$(MAKE) --no-print-directory -j3 --output-sync=target $(SUITES)
	$(RUN) coverage combine --quiet $(SUITES:%=.coverage.%)
	$(RUN) coverage report --skip-covered --fail-under 90

monitoring: ## Dashboards, traces and alerts on loopback (stop with `make down`)
	$(COMPOSE) --profile observability up -d prometheus jaeger grafana

test-alerts: ## Alert rules against synthetic series
	docker run --rm --network none -v $(CURDIR)/infra/prometheus:/p:ro --entrypoint promtool \
		prom/prometheus:v3.5.0 test rules /p/alerts.test.yml

test-model: ## Gradient, training and real generation tests
	$(RUN) pytest -q tests/test_ml.py tests/test_runtime.py tests/test_learning.py tests/test_language.py
	$(RUN) pytest -q -m model tests/test_lab_api.py tests/test_cli.py tests/test_experiment.py

test: ## Every test, model and service suites side by side
	@$(MAKE) --no-print-directory -j3 --output-sync=target test-rollout test-service test-lab test-model

image: ## Build the application image
	docker build -f infra/Dockerfile -t antibody:local .

app: credentials ## API and worker in containers on loopback (stop `serve` and `worker` first)
	mkdir -p .antibody/artifacts
	APP_UID=$$(id -u) APP_GID=$$(id -g) $(COMPOSE) --profile app up -d --wait

seed: ## Load the demonstration tenant from a finished experiment
	$(RUN) antibody seed

# Each process gets its own expiring login, not the owner's.
login = ANTIBODY_DATABASE_URL= ANTIBODY_DATABASE_URL_FILE=$(ANTIBODY_HOME)/logins/$(1)/database-url

serve: credentials ## API on 127.0.0.1:8300 (loads the model)
	$(call login,api) ANTIBODY_INSECURE_COOKIES=1 $(RUN) antibody serve

worker: credentials ## Background worker (loads the model)
	$(call login,worker) $(RUN) antibody worker

data: ## Generate the research dataset
	$(RUN) antibody data

experiment: ## Run or resume the planned repair experiment
	$(RUN) antibody experiment

train: experiment ## Same as experiment

evaluate: report ## Same as report

report: ## Analyse finished seeds and refresh the public evidence
	$(RUN) antibody report
	cp evidence/experiment.json web/public/evidence.json

measure: ## Repeat the speed, query-plan, diagnosis and changed-question measurements
	PYTHONPATH=. $(RUN) python bench/speed.py
	PYTHONPATH=. $(RUN) python bench/query_plans.py
	PYTHONPATH=. $(RUN) python bench/triage_study.py
	PYTHONPATH=. $(RUN) python bench/robustness.py

pooled: ## Run or resume the test of repairs from several incidents, then judge it
	PYTHONPATH=. $(RUN) python scripts/pooled_repair.py --plan configs/pooled.yaml --home .antibody/pooled
	PYTHONPATH=. $(RUN) python scripts/pooled.py --home .antibody/pooled
	cp evidence/pooled.json web/src/pooled.json

confirm: ## Run or resume the confirmation of the anchored repair, then judge it
	ANTIBODY_HOME=.antibody/confirmation $(RUN) antibody data --plan configs/confirmation.yaml
	ANTIBODY_HOME=.antibody/confirmation $(RUN) antibody experiment --plan configs/confirmation.yaml
	PYTHONPATH=. $(RUN) python scripts/confirmation.py --home .antibody/confirmation
	cp evidence/confirmation.json web/src/confirmation.json

site: ## Build the public site into web/dist-public (nothing is uploaded)
	cd web && npm run build:public

lighthouse: ## Lighthouse scores of the built public site
	cd web && npm run build:public
	cd web && { node_modules/.bin/vite preview --mode public --outDir dist-public --port 5303 --strictPort --base /demo/ & } && \
		trap "kill $$!" EXIT && sleep 2 && python3 ../scripts/lighthouse.py http://localhost:5303/demo/

check-site: ## Run a live experiment on a deployed site: make check-site SITE_URL=https://...
	cd web && SITE_URL="$(SITE_URL)" npx playwright test -c smoke.config.ts

compare-site: ## Show which pages of a new build look different from the published site (SITE_URL=https://...)
	cd web && npm run build:public
	cd web && SITE_URL="$(SITE_URL)" npx playwright test -c visual.config.ts --update-snapshots
	cd web && SITE_URL=http://localhost:5303/demo/ npx playwright test -c visual.config.ts

demo: ## Show the recorded results on http://127.0.0.1:5302/ (no model, no database)
	cd web && npm ci --ignore-scripts && npm run build:public
	python3 -m http.server 5302 --bind 127.0.0.1 --directory web/dist-public

expire: ## Delete unreported answers older than 90 days (DAYS=n)
	$(RUN) antibody expire --days $(or $(DAYS),90)

scan-image: ## Known vulnerabilities in the system packages of the built image
	python3 scripts/scan_image.py

track: ## Copy runs and released bundles to the local MLflow store
	$(RUN) antibody track

check-connection: ## Prove that the database refuses unencrypted and mistaken connections
	$(RUN) python scripts/connection_check.py

backup: ## Encrypted backup of the database and the model files; removes those older than 30 days
	$(RUN) python scripts/backup.py create

drill: ## Back up the database, restore it beside the original and compare
	$(RUN) python scripts/restore_drill.py

offsite: ## Send the newest backup to an object store in a container, fetch it and compare
	$(RUN) python scripts/offsite.py drill

recovery-drill: ## Go back to a moment between two changes of the database and compare
	$(RUN) python scripts/point_in_time_drill.py

staging: ## Install, upgrade, roll back and upgrade again in a separate installation (PREVIOUS=ref)
	$(RUN) python scripts/staging.py --previous $(or $(PREVIOUS),origin/main)

reproduce: ## Repeat one seed and both service flows from clean clones, and compare (80 minutes)
	$(RUN) python scripts/reproduce.py

legacy-audit: ## Audit the historical dataset (needs LAB and its phase30 interpreter)
	$(LAB)/phase30/.venv/bin/python -I scripts/legacy_audit.py

audit-packages: ## Known vulnerabilities in the locked packages
	uv export --frozen --no-dev --group ml --no-emit-project -q -o /dev/stdout \
		| uvx pip-audit -r /dev/stdin --require-hashes --disable-pip --progress-spinner off
	@version=$$(sed -n '/^name = "torch"$$/{n;s/version = "\([0-9.]*\).*/\1/p;q}' uv.lock); \
		echo "torch $$version"; curl -sfm 20 https://api.osv.dev/v1/query \
		-d "{\"package\":{\"name\":\"torch\",\"ecosystem\":\"PyPI\"},\"version\":\"$$version\"}" \
		| python3 -c "import json, sys; v = json.load(sys.stdin).get('vulns', []); print(len(v), 'advisories'); sys.exit(bool(v))"
	cd web && npm audit

security: audit-packages ## Packages, and secrets in the history
	gitleaks detect --no-banner --redact

audit: ## Fail while any mandatory requirement is open
	python3 scripts/rtm.py audit

$(CHECKS):
	@python3 scripts/phase.py run $@

phase: ## Run one roadmap phase's check: make phase ID=02b
	@python3 scripts/phase.py phase $(ID)

verify: ## Run every automatic check up to a phase: make verify SCOPE=14a
	@python3 scripts/phase.py verify $(or $(SCOPE),14a)

e2e: ## Investigate a learned failure with the real model (needs `serve`, no worker)
	$(RUN) python scripts/e2e.py

soak: ## Five minutes at normal load, watching memory and errors (needs a service started with ANTIBODY_RUNS_PER_MINUTE=1000)
	$(RUN) python bench/soak.py

qualify: credentials ## Load, backup, recovery, staging and the frozen evaluation, one after another (about 20 minutes)
	$(call login,api) ANTIBODY_INSECURE_COOKIES=1 ANTIBODY_RUNS_PER_MINUTE=1000 .venv/bin/antibody serve > .antibody/logs/qualify.log 2>&1 & \
		trap "kill $$!" EXIT; \
		curl -sf --retry 60 --retry-delay 1 --retry-connrefused -o /dev/null http://127.0.0.1:8300/readyz && \
		$(RUN) python bench/soak.py
	$(MAKE) --no-print-directory drill
	$(MAKE) --no-print-directory recovery-drill
	$(MAKE) --no-print-directory staging
	$(RUN) antibody report
	$(RUN) python scripts/acceptance.py > /dev/null || test $$? -eq 3
