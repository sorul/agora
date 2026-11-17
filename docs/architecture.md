# Agora architecture (Phase 0)

Agora is a local, multi-agent platform where fictional spokespeople of
Spanish political parties debate. Phase 0 delivers a tested
ports-and-adapters skeleton so later phases (LLM providers, streaming,
RAG, fact-checking, moderation) plug in without touching debate logic.

## Quick path

| Goal | Command |
|------|---------|
| Install backend | `poetry install` |
| Run backend | `poetry run uvicorn --factory agora.api.app:create_app` |
| Health check | `curl http://127.0.0.1:8000/api/health` -> `{"status":"ok"}` |
| Backend checks | `poetry run pytest`, `poetry run ruff check .`, `poetry run ruff format --check .`, `poetry run mypy` |
| Install frontend | `cd frontend && npm install` |
| Run frontend | `npm run dev` (proxies `/api` to `127.0.0.1:8000`) |
| Frontend checks | `npm run typecheck`, `npm test`, `npm run build`, `npm run lint` |

Configuration comes from `AGORA_*` environment variables or `.env`
(`AGORA_DATA_DIR`, default `data`; `AGORA_LOG_LEVEL`, default `INFO`).
`.env` is never committed.

## Module map

The backend uses a screaming layout: top-level packages name features,
not technical layers.

| Package | Role | Kind |
|---------|------|------|
| `agora.debate` | `Debate`, `DebateConfig`, `Intervention`; `DebateRepository` port; port errors | Domain + port |
| `agora.personas` | `Party`, fictional `Spokesperson` | Domain |
| `agora.knowledge` | `Citation` | Domain |
| `agora.verification` | `Claim`, `ClaimStatus` | Domain |
| `agora.billing` | `TokenUsage`, `CostRecord` | Domain |
| `agora.shared` | `NonEmptyStr`, `UtcDatetime`, `utc_now` | Shared kernel |
| `agora.llm.ports` | `LLMClient` port (`complete`, `stream`) and its messages | Port |
| `agora.llm.fake` | `FakeLLM`, deterministic in-memory client | Adapter |
| `agora.persistence.sqlite` | Connection, migrations, `SqliteDebateRepository` | Adapter |
| `agora.orchestration` | LangGraph state, graph, SQLite checkpointer | Application |
| `agora.api` | FastAPI factory, lifespan, `/api/health` | Inbound adapter |
| `agora.config` | `Settings` (pydantic-settings) | Composition |

The frontend (`frontend/`) is a Vite + React + strict TypeScript shell
with Spanish UI copy, tested with Vitest and Testing Library.

## Dependency rule

Dependencies point inwards:

```text
api, persistence, llm.fake  ->  orchestration  ->  ports  ->  domain
```

- Domain modules import only Pydantic and other domain modules.
- Domain and ports never import FastAPI, aiosqlite, LangGraph or a
  provider SDK.
- Orchestration talks to LLMs only through `LLMClient`.
- Adapters translate infrastructure errors into port errors
  (for example `sqlite3.IntegrityError` -> `DebateNotFoundError` or
  `DuplicateInterventionError`).

## Key decisions

| Decision | Rationale |
|----------|-----------|
| Frozen Pydantic v2 domain models | Immutable values, validation at construction, cheap serialization. |
| Money as `Decimal` (EUR) | No float rounding in cost limits; persisted as JSON text, round-trips losslessly. |
| Timestamps are aware UTC | Naive datetimes are rejected; other offsets are normalized to UTC. |
| aiosqlite + plain SQL migrations via `PRAGMA user_version` | No ORM to learn or configure; aiosqlite is already required by `langgraph-checkpoint-sqlite`. Each migration runs in one transaction. |
| Separate app DB and checkpoint DB | `data/agora.db` holds debates; `data/checkpoints.db` holds LangGraph state. Either can be reset or migrated without touching the other. |
| JSON-only graph state | `DebateGraphState` is a `TypedDict` of plain data. Checkpoint serializers restrict deserializing arbitrary types, so domain models are converted at the graph boundary. |
| `FakeLLM` for tests | Scripted or callable responses, recorded requests, word-count usage, streaming that reassembles exactly. No network or paid calls in tests. |
| `LLMRequest.metadata` | Carries `agent_id` and `purpose` so the Phase 1 cost gateway can attribute spend. |
| Absence of evidence is `unverifiable` | A claim is `refuted` only when cited evidence contradicts it. |

## Deferred on purpose

| Item | Phase | Note |
|------|-------|------|
| LiteLLM provider adapter, cost gateway, WebSockets | 1 | Provider keys (e.g. `OPENAI_API_KEY`) will be read from `.env`. |
| Qdrant, sentence-transformers, RAG | 2 | Not installed in Phase 0. |
| Web search | Later | `DebateConfig.web_search_enabled` defaults to `False`. It will be enforced architecturally: the search adapter is only wired into the graph when enabled, so a disabled debate has no code path to the web. |

## Reference repositories

`references/` holds third-party repositories used for inspiration only.
It is git-ignored and never modified.

| Repository | License | Use |
|------------|---------|-----|
| AI-Debate | MIT (LICENSE file) | Ideas only. |
| Agent-Debate | MIT (LICENSE file) | Ideas only. |
| revolution | MIT declared in `pyproject.toml`, no LICENSE file | Ideas only; no code copied. |
| ai-parliament | No license | Ideas only; no code copied. |
