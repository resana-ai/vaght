# The same interface in every Resana repository (handbook §5). `make help` lists the targets.
.DEFAULT_GOAL := help
.PHONY: help install dev down live lint format test test-unit test-integration e2e openapi api-types \
        events events-check chart images diagrams media media-capture media-stack docs config-table clean

MIRROR ?= docker.io
export MIRROR
COMPOSE = docker compose -f compose.yaml -f compose.core.yaml

help: ## list the targets
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

install: ## install Python and JavaScript dependencies from the lockfiles
	uv sync --locked --all-packages
	pnpm install --frozen-lockfile

dev: ## the whole product with Resana Core v2 (web :3500, API :9500, Core :8080, Mailpit :8025)
	test -f .env.dev || cp .env.dev.example .env.dev
	$(COMPOSE) up --build --watch

down: ## stop the stack and drop its volumes
	$(COMPOSE) down --volumes --remove-orphans

live: ## the live run against a running stack: sign in, book, call tools, read events
	uv run python scripts/live_check.py

lint: ## lint and type-check everything
	uv run ruff check . && uv run ruff format --check . && uv run mypy apps/api/src apps/sync/src packages scripts
	pnpm format:check && pnpm -r lint && pnpm -r typecheck

format: ## format Python and TypeScript
	uv run ruff check --fix . && uv run ruff format .
	pnpm format

test: ## unit + integration + contract tests (needs Docker for Testcontainers)
	uv run pytest --cov
	pnpm -r test

test-unit: ## fast tests only, no Docker
	uv run pytest -m "not integration and not contract"
	pnpm -r test

test-integration: ## API tests against a real PostgreSQL 18
	uv run pytest -m integration

e2e: ## Playwright e2e and axe checks of the web app against a running stack (web :3500, API :9500, Core :8080)
	pnpm --filter web e2e --project=desktop-fa --project=mobile-fa --project=desktop-en

openapi: ## export the OpenAPI document and regenerate the typed web client
	uv run python -m vaght_api.export_openapi > contracts/openapi/openapi.json
	cp contracts/openapi/openapi.json apps/api/openapi.json
	$(MAKE) api-types

api-types:
	pnpm --filter web api:types

events: ## export the JSON Schema of every published event into contracts/events/
	uv run python -m vaght_api.events.catalog contracts/events

events-check: ## check the event contracts and the manifest with Core's checker
	cd platform/core && uv run --frozen python -m resana_core.tools.check_event_contracts ../../contracts/events --manifest ../../deploy/resana/product.yaml

chart: ## lint and validate the Helm chart
	helm dependency build deploy/helm/vaght
	helm lint deploy/helm/vaght --strict
	helm template vaght deploy/helm/vaght | kubeconform -strict -summary -kubernetes-version 1.37.0 \
	  -schema-location default \
	  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json'

images: ## build every image for the local platform
	docker buildx bake --set '*.platform=' --load

diagrams: ## render architecture and deployment diagrams
	uv run --locked --group docs python docs/diagrams/render.py

media: ## build the public apps and capture anonymous English screens in docs/media/public-en
	pnpm --filter web build
	$(MAKE) media-capture

media-capture: ## capture the current production builds in a fresh browser
	pnpm --filter web exec playwright test e2e/public-demo.spec.ts --project=demo --workers=1

media-stack: ## optional guest recording on a seeded local stack with FFmpeg
	pnpm --filter web exec playwright test e2e/demo.spec.ts --project=demo --workers=1
	bash docs/make-gifs.sh

docs: diagrams media config-table ## all generated documentation

config-table: ## regenerate docs/configuration.md and the table in DEVELOPMENT.md
	uv run python scripts/config_table.py --write

clean: ## remove build output and caches
	rm -rf .pytest_cache .mypy_cache .ruff_cache .hypothesis .coverage coverage.xml \
	  apps/*/.next apps/*/coverage apps/*/playwright-report apps/*/test-results deploy/helm/*/charts
