# Open Voice Agent Studio — one entry point for every workflow. `make help` lists targets.
SHELL := /bin/sh
TEST_DB := postgresql+asyncpg://ovas:ovas@127.0.0.1:55432/ovas_test
PY_DIRS := packages services providers scripts .claude

.PHONY: help install dev up down check fmt lint typecheck test test-db gen gen-check e2e e2e-up e2e-run e2e-down version-check

help: ## List targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-11s %s\n", $$1, $$2}'

install: ## Install Python and JS dependencies
	uv sync
	pnpm install
	pnpm exec lefthook install

dev: ## Run the web app locally against the compose backend
	docker compose up -d --build api runtime tts-kokoro stt-whisper db
	pnpm dev

up: ## Build and start the whole stack
	docker compose up -d --build --wait

down: ## Stop the stack
	docker compose down

fmt: ## Format all code
	uv run ruff format $(PY_DIRS)
	uv run ruff check --fix $(PY_DIRS)
	pnpm exec prettier --write --log-level warn "apps/**/*.{ts,tsx,css,json}"

lint: ## Lint all code
	uv run ruff check $(PY_DIRS)
	uv run ruff format --check $(PY_DIRS)
	pnpm lint

version-check: ## Every package, the CHANGELOG (and a release tag) carry one version
	python3 scripts/version.py check

typecheck: ## Typecheck Python and TypeScript
	uv run pyright
	pnpm typecheck

test-db: ## Start the throwaway test database
	docker compose --profile test up -d --wait db-test

test: test-db ## Run all tests
	OVAS_DATABASE_URL=$(TEST_DB) uv run pytest -q --cov --cov-report=term --cov-fail-under=80
	pnpm test

gen: ## Regenerate JSON Schema and TS types from ovas-core
	scripts/gen.sh

gen-check: ## Fail if generated files are stale
	scripts/gen.sh check

agent-check: ## Vendored skills are linked for Claude Code
	python3 scripts/check_agent_setup.py

check: version-check agent-check lint typecheck gen-check test ## Everything CI runs

E2E := docker compose -p ovas-e2e -f docker-compose.yml -f docker-compose.e2e.yml
E2E_WEB_PORT ?= 5173
E2E_STUB_PORT ?= 8200

e2e: ## Browser end-to-end tests against a throwaway stack with the stub LLM
	$(MAKE) e2e-up
	$(MAKE) e2e-run; status=$$?; [ -n "$(KEEP)" ] || $(MAKE) e2e-down; exit $$status

e2e-up: ## Start the throwaway e2e stack and wait until the studio answers
	E2E_WEB_PORT=$(E2E_WEB_PORT) E2E_STUB_PORT=$(E2E_STUB_PORT) $(E2E) up -d --build --wait db stub-llm api runtime web
	@for i in $$(seq 1 60); do curl -sf http://localhost:$(E2E_WEB_PORT)/api/health >/dev/null && break; sleep 2; done

e2e-run: ## Run the browser e2e suite against a running e2e stack
	E2E_WEB_PORT=$(E2E_WEB_PORT) E2E_STUB_PORT=$(E2E_STUB_PORT) pnpm --filter @ovas/web e2e

e2e-down: ## Remove the e2e stack and its volumes
	$(E2E) down -v
