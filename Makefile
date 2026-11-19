SHELL := /bin/bash

# Fake LLM with visible streaming (no paid calls); override on the command
# line, e.g. `make back STREAM_DELAY=0`.
STREAM_DELAY ?= 0.05

# Provider keys (e.g. GEMINI_API_KEY) are read by litellm from the process
# environment, and Agora's settings do not export `.env` there: `dev` and
# `back` export it first. Tests and checks never load it.
ENV_FILE ?= .env
LOAD_ENV = set -a; [ ! -f '$(ENV_FILE)' ] || . '$(abspath $(ENV_FILE))'; \
  set +a

# Previous Agora servers are stopped before starting new ones; a port held
# by any other program is reported and never killed.
STOP_BACK = scripts/stop-port.sh 8000 'agora\.api\.app' backend
STOP_FRONT = scripts/stop-port.sh 5173 '$(CURDIR)/frontend/.*vite' frontend

.PHONY: help install dev back front stop test check

help: ## List the available commands
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / \
	  {printf "  make %-8s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## Install backend and frontend dependencies
	poetry install
	cd frontend && npm install

dev: stop ## Run backend and frontend together (Ctrl+C stops both)
	@echo 'Backend  http://127.0.0.1:8000'
	@echo 'Frontend http://localhost:5173'
	@$(LOAD_ENV); \
	AGORA_FAKE_STREAM_DELAY_SECONDS=$(STREAM_DELAY) \
	  poetry run uvicorn --factory agora.api.app:create_app & back=$$!; \
	for _ in $$(seq 60); do \
	  curl -s -o /dev/null http://127.0.0.1:8000/api/debates/defaults \
	    && break; \
	  kill -0 $$back 2>/dev/null || { wait $$back; exit 1; }; \
	  sleep 1; \
	done; \
	(cd frontend && exec npm run dev) & front=$$!; \
	stop() { kill $$back $$front 2>/dev/null; wait; exit 0; }; \
	trap stop INT TERM; \
	wait -n; stop

back: ## Run only the backend on http://127.0.0.1:8000
	@$(STOP_BACK)
	@$(LOAD_ENV); \
	AGORA_FAKE_STREAM_DELAY_SECONDS=$(STREAM_DELAY) \
	  poetry run uvicorn --factory agora.api.app:create_app

front: ## Run only the frontend on http://localhost:5173
	@$(STOP_FRONT)
	cd frontend && npm run dev

stop: ## Stop Agora servers left running on ports 8000 and 5173
	@$(STOP_BACK)
	@$(STOP_FRONT)

test: ## Run backend and frontend tests
	poetry run pytest -q tests
	cd frontend && npm test

check: ## Run linters, formatters and type checks (no fixes)
	poetry run ruff check .
	poetry run ruff format --check .
	poetry run mypy
	cd frontend && npm run typecheck && npm run lint
