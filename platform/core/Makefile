# Resana Core. `make help` lists the targets.
#   make check                        lint, typecheck and every test (Docker for integration)
#   make up / make down               the compose stack (a CORE_SECRET_KEY is kept in var/)
#   make vendor PRODUCT=../fori       export HEAD into ../fori/platform/core with VENDOR.json
.DEFAULT_GOAL := help
SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

UV ?= uv
MIRROR ?= docker.io
IMAGE ?= resana-core:dev
PROJECT ?= resana-core
CHART := deploy/helm/resana-core
PRODUCT ?=
REF ?= HEAD
CA_BUNDLE ?=
comma := ,
export MIRROR

.PHONY: help install lint fmt typecheck test test-unit test-integration check migrate serve \
	worker scheduler agents image up down smoke vendor vendor-check helm-lint helm-template

help: ## list the targets
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-18s %s\n", $$1, $$2}'

install: ## install the locked dependencies, dev tools included
	$(UV) sync --locked

lint: ## ruff lint and format check
	$(UV) run ruff check .
	$(UV) run ruff format --check .

fmt: ## format and fix what ruff can
	$(UV) run ruff format .
	$(UV) run ruff check --fix .

typecheck: ## mypy (strict) over the package, the vendor script and the tests that import it
	$(UV) run mypy
	$(UV) run mypy scripts/vendor.py tests/unit/test_vendor.py

test-unit: ## unit tests
	$(UV) run pytest tests/unit -q

test-integration: ## integration tests on real Postgres, Valkey, Mailpit and Dex containers
	$(UV) run pytest tests/integration -q

test: ## the whole suite in one run, as CI runs it
	$(UV) run pytest tests -q

check: lint typecheck test ## everything a commit must pass

migrate: ## upgrade the database at CORE_DATABASE_URL to head
	$(UV) run resana-core migrate

serve: ## the API on :8080
	$(UV) run resana-core serve --port 8080

worker: ## the worker (outbox relay, deliveries, scans, inbound SMTP, event handlers)
	$(UV) run resana-core worker

scheduler: ## the scheduler (one leader: outreach, expiries, cleanup, backlog, AI catalog)
	$(UV) run resana-core scheduler

agents: ## the agents role (drives Core-executed agent runs)
	$(UV) run resana-core agents

image: ## build the image; CA_BUNDLE=<pem> trusts a TLS-intercepting proxy during the build
	docker build --build-arg MIRROR=$(MIRROR) \
		$(if $(CA_BUNDLE),--secret id=ca$(comma)src=$(CA_BUNDLE)) -t $(IMAGE) .

up: ## start the compose stack (PROJECT=resana-core); the secret key is kept in var/
	@mkdir -p var && { test -s var/core-secret-key || openssl rand -hex 32 > var/core-secret-key; }
	CORE_SECRET_KEY=$${CORE_SECRET_KEY:-$$(cat var/core-secret-key)} \
		docker compose -p $(PROJECT) up --build --wait

down: ## stop the compose stack and delete its volumes
	docker compose -p $(PROJECT) down -v --remove-orphans

smoke: ## build, start and probe the compose stack, then remove it (scripts/smoke.sh)
	scripts/smoke.sh

vendor: ## PRODUCT=<repo> [REF=<commit|tag>]: vendor Core into <repo>/platform/core
	@test -n "$(PRODUCT)" || { echo "set PRODUCT=../<product>"; exit 2; }
	python3 scripts/vendor.py "$(PRODUCT)" --ref "$(REF)"

vendor-check: ## PRODUCT=<repo>: check <repo>/platform/core against its VENDOR.json
	@test -n "$(PRODUCT)" || { echo "set PRODUCT=../<product>"; exit 2; }
	python3 scripts/vendor.py --check --root "$(PRODUCT)/platform/core" --core .

helm-lint: ## lint the chart with its default, production and minimal values
	helm lint $(CHART)
	helm lint $(CHART) -f $(CHART)/values-production.yaml
	helm lint $(CHART) -f $(CHART)/ci/minimal-values.yaml

helm-template: ## render the chart with production values to stdout
	helm template core $(CHART) -f $(CHART)/values-production.yaml
