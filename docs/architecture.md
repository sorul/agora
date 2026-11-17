# Agora architecture (Phase 1)

Agora is a local, multi-agent platform where fictional spokespeople of
Spanish political parties debate. Phase 1 delivers a minimal but complete
debate: 2+ fictional participants, deterministic dynamic turns, token
streaming over WebSocket, SQLite persistence, a stop control and a
mandatory budget guard. Everything runs with `FakeLLM` and no API keys.

## Quick path

| Goal | Command |
|------|---------|
| Install backend | `poetry install` |
| Run backend | `poetry run uvicorn --factory agora.api.app:create_app` |
| Health check | `curl http://127.0.0.1:8000/api/health` -> `{"status":"ok"}` |
| Install frontend | `cd frontend && npm install` |
| Run frontend | `npm run dev` (proxies `/api` and `/ws` to `127.0.0.1:8000`) |
| Run a debate | Open `http://localhost:5173`, pick 2+ parties, create |
| Backend checks | `poetry run pytest`, `poetry run ruff check .`, `poetry run ruff format --check .`, `poetry run mypy` |
| Frontend checks | `npm run typecheck`, `npm test`, `npm run build`, `npm run lint` |

The root `README.md` has the full local run guide, including a
curl + WebSocket path without the UI.

## How a debate runs

```text
POST /api/debates ──> debate stored as `created`
WS /ws/debates/{id} ──> snapshot; client sends {"type":"start"}
DebateRunner task ──> graph: select_speaker -> speak -> ... -> finish
  speak ──> MeteredLLMClient (budget check) ──> FakeLLM | LiteLLM (stream)
  every step ──> EventBus (seq) ──> every subscribed WebSocket
```

1. `DebateRunner.start` launches one asyncio task per debate; the task is
   independent of any WebSocket, so disconnecting never stops a debate.
2. The coordinator picks each speaker; the graph streams the turn through
   the metered client and persists the completed intervention.
3. Events are persisted first, published second. A reconnecting client
   rebuilds its view from a snapshot plus live events with a higher `seq`.

## Module map

The backend uses a screaming layout: top-level packages name features.

| Package | Role | Kind |
|---------|------|------|
| `agora.debate` | `Debate`, `DebateConfig`, `Intervention`, `Round`; repository port; errors | Domain + port |
| `agora.personas` | `Party`, `Spokesperson`, `Participant`; fictional fixtures + idempotent seeding | Domain |
| `agora.billing` | `TokenUsage`, `CostRecord`, pricing port, `BudgetGuard`, `MeteredLLMClient`, LiteLLM price adapter | Domain + application |
| `agora.llm` | `LLMClient` port, `FakeLLM`, LiteLLM adapter, composition factory | Port + adapters |
| `agora.orchestration.coordinator` | Pure, LLM-free turn coordinator and `@ACRONYM` mention parsing | Application |
| `agora.orchestration` | LangGraph graph, Spanish prompts, `EventBus`, `DebateRunner`, checkpointer | Application |
| `agora.persistence.sqlite` | Connection, migrations, debate/persona/round/cost repositories | Adapter |
| `agora.api` | FastAPI factory + lifespan, REST routes, WebSocket route, schemas | Inbound adapter |
| `agora.knowledge`, `agora.verification` | `Citation`, `Claim` (unused until Phase 2+) | Domain |
| `agora.config` | `Settings` (pydantic-settings, `AGORA_*`) | Composition |

Dependencies point inwards:

```text
api, persistence, llm adapters  ->  orchestration, billing  ->  ports  ->  domain
```

- Domain and ports never import FastAPI, aiosqlite, LangGraph or litellm.
- `agora.llm.factory` is the only place that builds LLM clients.
- litellm is imported only through `agora.llm.litellm_support`.

## LLM access and cost

**Every LLM call goes through `MeteredLLMClient`.** It is the only client
orchestration receives; it wraps the inner `FakeLLM` or LiteLLM client.

| Step | Behaviour |
|------|-----------|
| Attribution | Requests must carry `debate_id`, `agent_id`, `purpose` metadata, or the call is refused. |
| Price lookup | Settings overrides, then `fake/*` models (configurable rate, default 0), then litellm's bundled price map. Unknown price -> refused (`pricing_unavailable`). |
| Pre-call guard | Worst case = counted prompt tokens + `max_tokens` output. Exceeding the remaining budget -> refused (`budget_exhausted`); the provider is never called. |
| Recording | One `CostRecord` per completed call from reported usage; missing usage records the estimate flagged `estimated`. |
| Currency | litellm prices are USD; converted with `AGORA_USD_TO_EUR_RATE`. Money is `Decimal` in EUR, sent as decimal strings. |
| Refusal effect | Debate becomes `paused` with the reason and a Spanish message. |

The LiteLLM adapter forces the local price map
(`LITELLM_LOCAL_MODEL_COST_MAP=True`, no network at import), silences
litellm logging, maps timeouts/auth/rate-limit/API errors to
`agora.llm.errors` with safe messages, and never logs credentials.
Word limits become `max_tokens` via `AGORA_WORDS_TO_TOKENS_FACTOR`.

## Turn coordinator

Pure functions over a JSON-serializable state. Rules run in priority
order; the first that returns a speaker wins.

| Rule | Picks |
|------|-------|
| `moderator_priority` | The moderator's target (hook for Phase 5). |
| `pending_reply` | The oldest party addressed with `@ACRONYM` that still owes a reply. |
| `opening` | Round 1: every participant once, in configured order. |
| `balance` | Fewest turns this round, then least recently spoken, then order. |

Guards on every rule: a per-agent cap of
`ceil(max_interventions_per_round / participants) + 1` turns per round,
and no consecutive turns while an alternative exists.

A round ends with one of these reasons:

| Reason | When |
|--------|------|
| `max_interventions` | The round reached `max_interventions_per_round`. |
| `all_spoke` | Everyone spoke and no reply is pending. |
| `no_eligible_speaker` | Every participant hit the cap. |
| `no_rule_matched` | Defensive fallback. |

Every turn adds one intervention, so each round ends within
`max_interventions_per_round` decisions and the debate after `rounds`
rounds.

## Orchestration

| Piece | Responsibility |
|-------|----------------|
| Graph | `initialize -> select_speaker -> speak` or `end_round -> finish`; JSON-only state, thread id = debate id, explicit `recursion_limit`. |
| `DebateContext` | Runtime dependencies (repositories, metered client, event sink) closed over by nodes, plus the live intervention mirror. |
| `DebateRunner` | One task and one SQLite connection per running debate; start/stop/shutdown; maps outcomes to statuses. |
| `EventBus` | Assigns a per-debate monotonic `seq`; never awaits on publish; bounded queue (1000) per subscriber; an overflowing subscriber is dropped. |

**Why one SQLite connection per debate run.** Repositories commit per
statement and roll back on errors. A connection shared by concurrent
debates could commit or roll back another debate's half-done work. A
private connection per run avoids that; SQLite in WAL mode serializes
writes across connections. API request handlers share one connection and
serialize the only write (debate creation) with a lock.

| Outcome | Status | Reason |
|---------|--------|--------|
| Graph completes | `finished` | — |
| Moderator stop | `stopped` | `moderator_stop` |
| Server shutdown | `stopped` | `server_shutdown` |
| Budget refusal | `paused` | `budget_exhausted` or `pricing_unavailable` |
| LLM error | `failed` | `llm_timeout`, `llm_authentication`, `llm_rate_limit`, ... |
| Unexpected error | `failed` | `internal_error` |

On stop, the live intervention is announced as `intervention.cancelled`,
its partial text is discarded and the open round is closed `cancelled`.

## HTTP API

| Method | Path | Result |
|--------|------|--------|
| `GET` | `/api/health` | `{"status":"ok"}` |
| `GET` | `/api/parties` | Parties with their fictional spokesperson |
| `GET` | `/api/debates/defaults` | Default `DebateConfig` |
| `POST` | `/api/debates` | `{question, party_ids, config?}` -> `201` debate; `422` with `detail` for <2, duplicate or unknown parties, invalid limits, or web search enabled |
| `GET` | `/api/debates/{id}` | `{debate, participants, rounds, interventions, costs}`; `404` if unknown |

## WebSocket protocol (`/ws/debates/{id}`)

Every server message: `{type, debate_id, intervention_id, seq, payload}`.
Client messages: `{"type":"start"}` and `{"type":"stop"}`.

| Type | Payload | Notes |
|------|---------|-------|
| `debate.snapshot` | GET detail + `live_intervention` (`null` or started fields + `text`) | Sent once on connect; its `seq` is the cursor. |
| `debate.status` | `status`, `reason`, `message` | `message` is Spanish or `null`. |
| `round.started` | `round_number` | |
| `round.completed` | `round_number`, `status`, `reason` | `completed` or `cancelled`. |
| `intervention.started` | `intervention_id`, `party_id`, `acronym`, `display_name`, `round_number`, `sequence`, `kind`, `reason`, `addressed_by` | |
| `intervention.token` | `text` | Append to that intervention id only. |
| `intervention.completed` | `intervention` | Same shape as REST interventions. |
| `intervention.cancelled` | `reason` | Discard the partial text. |
| `cost.updated` | `total_eur`, `by_agent`, `remaining_eur`, `max_cost_eur` | Decimal strings. |
| `error` | `code`, `message` | `seq: null` when replying to a client message. |

| Rule | Behaviour |
|------|-----------|
| Ordering | Live events have `seq` > snapshot cursor; clients ignore `seq <= cursor`. |
| Unknown debate | `error` then close `4404`. |
| Slow client | Close `1013`; reconnect for a fresh snapshot. |
| Disconnect | Only unsubscribes; the debate keeps running. |

## Settings

All settings are environment variables (or `.env`, never committed).

| Variable | Default | Meaning |
|----------|---------|---------|
| `AGORA_DATA_DIR` | `data` | Holds `agora.db` (app) and `checkpoints.db` (LangGraph). |
| `AGORA_LOG_LEVEL` | `INFO` | Logging level. |
| `AGORA_LLM_BACKEND` | `fake` | `fake` (no keys, no network) or `litellm`. |
| `AGORA_DEFAULT_MODEL` | `fake/debate` | Model when a spokesperson has no override. |
| `AGORA_LLM_TIMEOUT_SECONDS` | `60.0` | Per-call timeout. |
| `AGORA_LLM_TEMPERATURE` | `0.7` | Sampling temperature. |
| `AGORA_FAKE_STREAM_DELAY_SECONDS` | `0.0` | Delay between fake tokens (makes streaming visible). |
| `AGORA_USD_TO_EUR_RATE` | `0.92` | Manually maintained conversion rate. |
| `AGORA_FAKE_PRICE_USD_PER_1K_TOKENS` | `0` | Price of `fake/*` models. |
| `AGORA_WORDS_TO_TOKENS_FACTOR` | `1.6` | Tokens per Spanish word for `max_tokens`. |
| `AGORA_PRICE_OVERRIDES_USD_PER_1K_TOKENS` | `{}` | JSON: model -> `[input, output]` USD per 1k tokens. |

Provider keys for `litellm` (e.g. `OPENAI_API_KEY`) are read by litellm
from the environment.

Debate limits (`DebateConfig`, per debate): `rounds` 3,
`max_interventions_per_round` 10, `max_words_per_intervention` 300
(20–2000), `max_cost_eur` 1.0.

## Factual integrity

| Rule | Phase 1 behaviour |
|------|-------------------|
| Participants | Fictional parties and spokespeople only (`is_fictional`); no real names or real positions. |
| Grounding | `grounding_mode = simulation`: no documents, no citations generated. |
| Labelling | The UI always shows "Modo simulación" and labels every statement "Declaración simulada". |
| Web search | Disabled; the API rejects `web_search_enabled: true`. |

## Frontend

Vite + React + strict TypeScript, Spanish UI copy, container/presentational
split. No state library: a pure reducer plus a WebSocket hook.

| Path | Role |
|------|------|
| `src/api/` | DTO types, REST client (`ApiError` with Spanish messages), `formatEur` |
| `src/debate/protocol.ts` | WebSocket events as a discriminated union |
| `src/debate/debateReducer.ts` | Pure: snapshot reset, `seq` cursor, live text keyed by intervention id |
| `src/debate/useDebateSocket.ts` | Opens the socket, dispatches events, `start()`/`stop()`, one reconnect on `1013` per snapshot |
| `src/components/` | `SimulationNotice`, `PartySelector`, `DebateSetupForm`, `DebateStatusBar`, `InterventionList`, `InterventionCard`, `StopButton` |
| `src/containers/` | `DebateSetupContainer` (loads parties + defaults, posts), `DebateContainer` (socket; sends `start` once for a `created` debate) |

## Known limitations

| Limitation | Impact |
|------------|--------|
| `seq` lives in memory | Restarting the server resets sequence numbers. |
| No startup reconciliation | A debate left `running` by a crash stays `running` in the database. |
| No resume | `paused` debates cannot continue yet; budget extension is a later phase. |
| No hard output truncation | Real LLM output length is bounded by `max_tokens`, not cut to the word limit. |
| Cancelled streams record no cost | Providers may still bill them, so spend can be under-counted. |
| `.env.example` missing | Permission rules blocked creating it; add it manually. |

## Deferred on purpose

| Item | Phase |
|------|-------|
| RAG, ingestion, Qdrant, embeddings, citations | 2 |
| Fact-checker | Later |
| Pause/resume, budget extension, moderator interventions, topic change | Later |
| LLM coordinator fallback | 5 |
| Parallel openings, summaries | Later |
| Debate history browser | Later |
| Web search (wired only when enabled, so a disabled debate has no code path to the web) | Later |

## Reference repositories

`references/` holds third-party repositories used for inspiration only.
It is git-ignored and never modified.

| Repository | License | Use |
|------------|---------|-----|
| AI-Debate | MIT (LICENSE file) | Ideas only. |
| Agent-Debate | MIT (LICENSE file) | Ideas only. |
| revolution | MIT declared in `pyproject.toml`, no LICENSE file | Ideas only; no code copied. |
| ai-parliament | No license | Ideas only; no code copied. |
