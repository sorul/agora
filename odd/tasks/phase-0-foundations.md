# Phase 0 — Foundations

## Objective

Lay the foundations of the Agora multi-agent political debate platform:
project structure, Poetry and frontend tooling, domain models, `.env`
configuration, SQLite persistence, basic LangGraph integration with
`langgraph-checkpoint-sqlite`, a `FakeLLM` adapter, and automated tests.

## Problem / why

Phases 1–6 need a stable, tested skeleton with clear ports-and-adapters
boundaries so debate logic never couples to an LLM provider, storage, or
transport. Nothing exists yet (empty repo, only a bare `pyproject.toml`).

## Scope (authorized: Phase 0 only)

In scope: structure, tooling (ruff, mypy, pytest, Vite, Vitest, tsc), domain
models, settings, SQLite schema + migrations + debate repository, LLM port +
`FakeLLM`, minimal LangGraph graph with SQLite checkpointer, FastAPI app
factory with health endpoint, minimal React shell, architecture doc.

Out of scope: LiteLLM, WebSockets, cost gateway, personas repository, RAG,
Qdrant, sentence-transformers, fact-checker, moderation (Phases 1–6).

## Constraints

- Mandatory stack; no substitutions without approval.
- Python: type hints, single quotes, 2-space indent, 80-column lines.
- Code/identifiers/comments/docs in English; UI and prompts in Spanish.
- No real paid LLM calls in tests. Reference repos under `references/` are
  read-only and excluded from version control.
- `.env` is never committed; `.env.example` documents variables.

## Key decisions

- Single root `pyproject.toml` (`src/agora`), frontend in `frontend/`.
- Domain models: frozen Pydantic v2 models; money as `Decimal`.
- SQLite via `aiosqlite` (already a dependency of
  `langgraph-checkpoint-sqlite`) with plain SQL migrations; no ORM.
- App data and LangGraph checkpoints live in separate SQLite files.
- LiteLLM, Qdrant and sentence-transformers are deferred to their phases.
- Delivery strategy: `single-pr` — no remote and no base commit exist yet;
  the user reviews Phase 0 locally as a whole, work-unit commits keep it
  reviewable.

## Tasks

- [x] T1 Tooling and configuration: Poetry deps, ruff/mypy/pytest config,
      `.gitignore`, `.env.example`, `agora.config` settings + tests.
- [x] T2 Domain models (debate, personas, verification, billing) + tests.
- [x] T3 LLM port (`complete`, `stream`) + `FakeLLM` adapter + tests.
- [x] T4 SQLite persistence: connection, migrations, debate repository +
      tests.
- [x] T5 Basic LangGraph graph with `AsyncSqliteSaver` checkpointer +
      tests (state recovered by thread id).
- [x] T6 FastAPI app factory + `/api/health` + test.
- [x] T7 Frontend: Vite + React + TS shell (Spanish UI), Vitest test,
      `tsc` check.
- [x] T8 Architecture documentation (`docs/architecture.md`).

## Acceptance criteria

- `poetry run pytest`, `poetry run ruff check`, `poetry run ruff format
  --check`, `poetry run mypy` pass.
- `npm test`, `npm run typecheck`, `npm run build` pass in `frontend/`.
- App starts (`uvicorn --factory agora.api.app:create_app`) and
  `/api/health` returns OK.

## Route

- Delegated direct: one bounded writer (Writer trigger: 2+ non-trivial
  files). Parent spot-checks one verification command.

## Progress / evidence

- T1 (delegated writer): RED `pytest` -> collection error (no
  `agora.config`); GREEN `pytest -q` -> 4 passed; `ruff check` clean;
  `ruff format --check` clean (no formatter conflict warnings); `mypy` ->
  no issues; `poetry check` -> All set. `requires-python` widened to
  `>=3.12,<4.0` because langchain-core requires an upper bound.
  `.env.example` could not be written: the writer's permission settings
  deny `.env*` paths (pending, needs the user/parent).
- T1 commit: `b9f8131`.
- T2 (delegated writer): RED `pytest` -> 2 collection errors (modules
  missing); GREEN `pytest -q` -> 28 passed; `ruff check` clean; `mypy` ->
  no issues in 20 files. Added `agora.shared.types` (NonEmptyStr,
  UtcDatetime normalized to UTC, utc_now) as a tiny shared kernel.
- T2 commit: `f2cd6ae`.
- T3 (delegated writer): RED `pytest tests/llm` -> collection error;
  GREEN `pytest -q` -> 37 passed; `ruff check` clean; `mypy` -> no issues
  (includes `client: LLMClient = FakeLLM(...)` structural check).
- T3 commit: `dbb16f8`.
- T4 (delegated writer): RED `pytest tests/persistence` -> 2 collection
  errors; GREEN `pytest -q` -> 47 passed; `ruff check` clean; `mypy` -> no
  issues in 34 files. Integrity errors are translated to port-level
  `DebateNotFoundError` / `DuplicateInterventionError`
  (`agora/debate/errors.py`) so sqlite3 never leaks past the adapter.
- T4 commit: `0b547ba`.
- T5 (delegated writer): APIs verified in installed sources
  (langgraph 1.2.22 `StateGraph[StateT, ContextT=None, ...]`, `compile(
  checkpointer=...)`, `aget_state`; langgraph-checkpoint-sqlite 3.1.3
  `AsyncSqliteSaver.from_conn_string` async context manager + `setup()`).
  RED `pytest tests/orchestration` -> collection error; GREEN `pytest -q`
  -> 49 passed, no warnings; `mypy` -> no issues in 40 files. State is a
  plain TypedDict (`turns` reduced with `operator.add`).
- T5 commit: `d8228c7`.
- T6 (delegated writer): RED `pytest tests/api` -> collection error;
  GREEN `pytest -q` -> 51 passed; `mypy` -> no issues in 47 files.
  Runtime: `AGORA_DATA_DIR=<scratch> uvicorn --factory
  agora.api.app:create_app --port 8765` -> startup complete,
  `curl /api/health` -> `{"status":"ok"}` (200), clean shutdown, `agora.db`
  created.
- T6 commit: `d7293cf`.
- T7 (delegated writer): `npm create vite@latest -- --template react-ts`
  (Vite 8.3.8, React 19, TypeScript 7.0.2, oxlint instead of ESLint — kept
  as `lint`). Boilerplate assets/README/public removed. RED `vitest run`
  -> 1 failed file (template App); GREEN `npm test` -> 1 passed;
  `npm run typecheck` ok; `npm run build` ok; `npm run lint` exit 0.
- T7 commit: `c5c8003`.
- T8 (delegated writer): `docs/architecture.md` written (passive doc,
  structural readback only; no RED applicable). Final verification:
  `poetry check` All set; `ruff check .` All checks passed;
  `ruff format --check .` 50 files already formatted; `mypy` no issues in
  47 files; `pytest -q` 51 passed; uvicorn + `curl /api/health` ->
  `{"status":"ok"}` (T6); frontend typecheck ok, `npm test` 1 passed,
  `npm run build` ok, `npm run lint` exit 0.
- Pending: `.env.example` (writer permission settings deny `.env*`
  paths). T8 commit hash recorded in git history (`docs:` commit).

## Next step

Create `.env.example` (blocked for the writer), then user review of the
Phase 0 branch; Phase 1 (LiteLLM adapter, cost gateway, WebSockets).
