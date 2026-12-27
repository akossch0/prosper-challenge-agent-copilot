# Prosper Challenge — run everything from the repo root.
# Dependencies are managed with uv (https://docs.astral.sh/uv/).

PROJECT  := backend
FRONTEND ?= frontend
PORT     ?= 7860
BASE_URL ?= http://localhost:$(PORT)

# `make sim AGENT=clinic_scheduler SCENARIO=sched_book_happy MODEL=gpt-6.1-terra RUNS=1`
SIM_FLAGS := $(if $(AGENT),--agent $(AGENT)) $(if $(SCENARIO),--scenario $(SCENARIO)) $(if $(MODEL),--model $(MODEL)) $(if $(RUNS),--runs $(RUNS))

.PHONY: help install run dev demo test test-ui lint fmt typecheck build e2e e2e-update check seed sim health clean

help: ## Show available targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-11s\033[0m %s\n", $$1, $$2}'

install: ## Install both sides' dependencies from their lock files (uv, npm)
	uv sync --directory $(PROJECT)
	npm --prefix $(FRONTEND) ci

run: ## Run the voice agent (then open http://localhost:7860/client)
	uv run --directory $(PROJECT) python bot.py --port $(PORT)

dev: ## Both dev servers: UI http://localhost:5175 (reloads), API on PORT (restart it after a backend change)
	@test -d $(FRONTEND)/node_modules || npm --prefix $(FRONTEND) ci
	@trap 'kill 0' INT TERM EXIT; \
		DEV=1 uv run --directory $(PROJECT) python bot.py --port $(PORT) & \
		PROSPER_BACKEND=http://localhost:$(PORT) npm --prefix $(FRONTEND) run dev & \
		wait

demo: ## Build the frontend and serve it from the backend at http://localhost:7860/ (PORT)
	@test -d $(FRONTEND)/node_modules || npm --prefix $(FRONTEND) ci
	npm --prefix $(FRONTEND) run build
	PROSPER_FRONTEND_DIST=$(abspath $(FRONTEND))/dist uv run --directory $(PROJECT) python bot.py --port $(PORT)


test: ## Run the backend unit and API tests (no network)
	uv run --directory $(PROJECT) pytest -q -n 4

test-ui: ## Run the frontend unit tests (Vitest)
	npm --prefix $(FRONTEND) test

lint: ## Lint and format check (ruff)
	uv run --directory $(PROJECT) ruff check .
	uv run --directory $(PROJECT) ruff format --check .

fmt: ## Fix lint and format (ruff)
	uv run --directory $(PROJECT) ruff check --fix .
	uv run --directory $(PROJECT) ruff format .

typecheck: ## Type-check the frontend (tsc)
	npm --prefix $(FRONTEND) run typecheck

build: ## Build the frontend into frontend/dist/
	npm --prefix $(FRONTEND) run build

e2e: build ## Browser tests of the key UI states and what a user can do (Playwright, scratch database on E2E_PORT, default 7895)
	npm --prefix $(FRONTEND) run e2e

e2e-update: build ## Accept the current look as the new screenshots (only after an intended change)
	npm --prefix $(FRONTEND) run e2e -- --update-snapshots

# `make -j4 check` runs the parts side by side.
check: lint test test-ui e2e ## Every check: lint, types, unit, API and browser tests

seed: ## Reset the database and seed the three baseline agents
	uv run --directory $(PROJECT) python -m app.seed

sim: ## Simulated text calls against scenarios (AGENT=, SCENARIO=, MODEL=, RUNS=); evidence in backend/evidence/
	uv run --directory $(PROJECT) python -m harness run $(SIM_FLAGS)


health: ## Check a running backend: GET /api/health
	@curl -fsS $(BASE_URL)/api/health && echo

clean: ## Remove what installing and building made (never the database or evidence)
	rm -rf $(PROJECT)/.venv $(FRONTEND)/node_modules $(FRONTEND)/dist $(FRONTEND)/test-results
	find $(PROJECT) -type d -name __pycache__ -prune -exec rm -rf {} +
