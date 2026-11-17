# Agora architecture (Phase 1.1)

Agora is a local, multi-agent platform where fictional spokespeople of
Spanish political parties debate. Phase 1 delivers a minimal but complete
debate: 2+ fictional participants, deterministic dynamic turns, token
streaming over WebSocket, SQLite persistence, a stop control and a
mandatory budget guard. Everything runs with `FakeLLM` and no API keys.

Phase 1.1 is a stabilization pass, with no new features:

| Fix | Where to read |
|-----|---------------|
| Every LLM call is recorded, also when cancelled or cut by a crash | [Call ledger](#call-ledger-and-accounting-statuses) |
| Interventions never exceed the word limit | [Word limit](#word-limit) |
| `seq` survives restarts | [Durable event ordering](#durable-event-ordering) |
| A crash leaves debates `interrupted`, not `running` | [Startup recovery](#startup-recovery) |
| The UI reconnects on its own and classifies errors | [Frontend](#frontend) |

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
| Recording | Write-ahead call ledger: one row per call, updated in place (see below). |
| Currency | litellm prices are USD; converted with `AGORA_USD_TO_EUR_RATE`. Money is `Decimal` in EUR, sent as decimal strings. |
| Refusal effect | Debate becomes `paused` with the reason and a Spanish message. |

The LiteLLM adapter forces the local price map
(`LITELLM_LOCAL_MODEL_COST_MAP=True`, no network at import), silences
litellm logging, maps timeouts/auth/rate-limit/API errors to
`agora.llm.errors` with safe messages, and never logs credentials.
Word limits become `max_tokens` via `AGORA_WORDS_TO_TOKENS_FACTOR`, times
`AGORA_MAX_TOKENS_HEADROOM_FACTOR` (see [Word limit](#word-limit)).

### Call ledger and accounting statuses

Before calling the provider, the metered client inserts one cost row
(unique `call_id`) with status `pending` and the worst-case estimate.
When the call ends, the same row is updated, so a call is never counted
twice.

| Status | When | Cost |
|--------|------|------|
| `pending` | Call in flight (or the process died during it) | Worst case |
| `actual` | Finished with provider usage | From usage |
| `estimated` | Finished without usage | Worst case |
| `incomplete` | Cancelled, error, timeout, early close or crash | Prompt tokens + output received so far (a crash keeps the worst case) |

- The final ledger write runs shielded, so a second cancellation cannot
  skip it; the cancellation is re-raised afterwards.
- Budget totals (`total_eur`, `remaining_eur`) count every status.
- Costs payloads (GET detail, snapshot, `cost.updated`) also carry
  `actual_eur` (confirmed), `estimated_eur` (`estimated` + `incomplete` +
  `pending`) and `has_incomplete`.
- Legacy rows: flag `estimated` -> `estimated`, otherwise `actual`.

### Word limit

| Layer | Behaviour |
|-------|-----------|
| Prevention | The prompt states the limit; `max_tokens` gets `AGORA_MAX_TOKENS_HEADROOM_FACTOR` (1.25) so the provider does not cut mid-word. |
| Enforcement | `orchestration/word_limit.WordLimiter` filters deltas in the speak node. Words are Unicode `\S+`; punctuation stays attached. |
| On overflow | When word N+1 starts, the node stops, closes the stream (ledger `incomplete`, or `actual` if usage arrived) and marks the intervention `truncated`. |

Streamed text always equals persisted text. `FakeLLM(chunk_chars=n)`
emits fixed-size deltas that split words, for tests.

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
| `EventBus` | Assigns a per-debate monotonic, durable `seq` (see below); emission is atomic; bounded queue (1000) per subscriber; an overflowing subscriber is dropped. |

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
| Crash (found at next startup) | `interrupted` | `server_crash` or `server_crash:checkpoint_mismatch` |
| Budget refusal | `paused` | `budget_exhausted` or `pricing_unavailable` |
| LLM error | `failed` | `llm_timeout`, `llm_authentication`, `llm_rate_limit`, ... |
| Unexpected error | `failed` | `internal_error` |

On stop, the live intervention is announced as `intervention.cancelled`,
its partial text is discarded and the open round is closed `cancelled`.

### Durable event ordering

`seq` is allocated hi/lo per debate through the `EventSequenceStore`
port (SQLite adapter on its own connection, atomic
`INSERT … ON CONFLICT … RETURNING`).

- The bus reserves blocks of 256 and persists the high-water mark, so
  there is no write per token.
- A fresh process loads the persisted high water: new `seq` values and the
  snapshot cursor are above everything emitted before the restart.
- `seq` may have gaps (unused rest of a block). Clients must only rely on
  "strictly increasing".
- `publish` may suspend while reserving a block; the speak node updates
  the live mirror right after publishing.
- Each intervention stores the `seq` of its `intervention.completed`
  event (`event_seq`). Tokens stay ephemeral.

### Startup recovery

Before serving, the app lifespan runs `reconcile_interrupted_debates`.
For each debate still `running` (left so by `kill -9`, power loss, …),
in its own transaction:

1. Open rounds -> `cancelled`.
2. `pending` ledger rows -> `incomplete` (keeping the worst case).
3. Status -> `interrupted`, reason `server_crash`.
4. The checkpoint's `next_sequence` is compared with the persisted
   interventions; a mismatch is logged (ids and numbers only) and the
   reason becomes `server_crash:checkpoint_mismatch`.
5. A `debate.status` event with the message 'El debate se interrumpió por
   un cierre inesperado del servidor.' is published.

Recovery is idempotent (only `running` rows change) and never resumes
generation: `start` on an interrupted debate answers `not_startable`.

### Migrations

| # | Change |
|---|--------|
| 3 | `cost_records.call_id` (legacy `legacy-<id>`, unique index) and `accounting_status` |
| 4 | `interventions.truncated` (default 0) |
| 5 | `debate_event_sequences` table and `interventions.event_seq` (nullable) |

The `interrupted` status needs no migration (status is TEXT).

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
| `intervention.completed` | `intervention` | Same shape as REST interventions (incl. `truncated`) except `event_seq`, which is the envelope `seq`. |
| `intervention.cancelled` | `reason` | Discard the partial text. |
| `cost.updated` | `total_eur`, `by_agent`, `remaining_eur`, `max_cost_eur`, `actual_eur`, `estimated_eur`, `has_incomplete` | Decimal strings; see the call ledger. |
| `error` | `code`, `message` | `seq: null` when replying to a client message. |

| Rule | Behaviour |
|------|-----------|
| Ordering | Live events have `seq` > snapshot cursor; clients ignore `seq <= cursor`. After a restart the new snapshot cursor is above every earlier `seq`. |
| Unknown debate | `error` then close `4404`. |
| Slow client | Close `1013`; the client reconnects for a fresh snapshot. |
| Reconnect | Always yields a fresh snapshot; the client adopts its `seq` as cursor. |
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
| `AGORA_MAX_TOKENS_HEADROOM_FACTOR` | `1.25` | Extra `max_tokens` (≥ 1) so the provider never cuts before the word limiter. |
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
| `src/debate/debateReducer.ts` | Pure: snapshot reset, `seq` cursor, live text keyed by intervention id, error clearing |
| `src/debate/useDebateSocket.ts` | One live socket, dispatches events, `start()`/`stop()`/`retry()`, bounded reconnect |
| `src/debate/alerts.ts` | Pure classification of connection, blocking and noncritical alerts |
| `src/components/` | `SimulationNotice`, `PartySelector`, `DebateSetupForm`, `DebateStatusBar`, `InterventionList`, `InterventionCard`, `StopButton` |
| `src/containers/` | `DebateSetupContainer` (loads parties + defaults, posts), `DebateContainer` (socket; sends `start` once for a `created` debate) |

### Reconnection

| Rule | Behaviour |
|------|-----------|
| Trigger | Any unexpected close or error. |
| Backoff | 500 ms, doubling, capped at 10 s; 8 attempts, then `lost` with a **Reintentar** button. Deterministic (no jitter). |
| Reset | The attempt counter resets when a snapshot arrives; the connection is `open` only then. |
| One socket | A replaced socket has its listeners removed; its events are ignored. |
| No retry | Unmount or new debate, close `4404`, or a terminal status (`finished`, `stopped`, `failed`, `interrupted`). |
| State | The fresh snapshot replaces the state; events with `seq <= cursor` are dropped, so no intervention or text is duplicated. |
| `start` | Sent once per mount, only when the socket is open and the snapshot says `created`; never re-sent on reconnect. |
| `stop` | Not queued: while disconnected it is reported as not sent (the debate may have ended meanwhile) and cleared by the next snapshot. |

### Errors shown to the moderator

| Kind | Examples | Lifecycle |
|------|----------|-----------|
| Connection | Reconnecting, lost, stop not sent | Not dismissable; disappears once a snapshot arrives. |
| Blocking | `debate_not_found` | Not dismissable. |
| Noncritical | `not_running`, `already_running`, `invalid_message`, `not_startable` | **Cerrar**; also cleared by the next status change or snapshot. |
| Terminal state | `paused`, `stopped`, `failed`, `interrupted` | Not an alert: the status bar always explains it, from the message, the reason or a default text. |

Costs show the confirmed amount first and the estimated part labelled
(`0,0123 € (estimado: 0,0040 €) / 1 €`), plus 'Incluye llamadas
interrumpidas con coste estimado' when `has_incomplete`. Truncated
interventions read 'Intervención recortada al límite de palabras'.

## Known limitations

| Limitation | Impact |
|------------|--------|
| No resume | `paused` and `interrupted` debates cannot continue; budget extension is a later phase. |
| Incomplete calls are estimates | Cancelled or crashed calls record prompt + received output (or the worst case after a crash); the provider's real bill may differ. |
| Truncation is at word level | A truncated intervention may end mid-sentence. |
| `seq` gaps | After a restart `seq` jumps to the next 256 block. |
| Reconnect gives up | After 8 failed attempts (about 46 s) the moderator must press **Reintentar**. |
| `.env.example` missing | See below. |

### `.env.example`

Creating it is blocked for the agents that built Phase 1 and 1.1 (parent
and writers) with "File is in a directory that is denied by your
permission settings". It was not bypassed. Create it manually with:

```text
# Agora settings (prefix AGORA_).
AGORA_DATA_DIR=data
AGORA_LOG_LEVEL=INFO

# LLM provider keys (optional until live models are enabled).
# OPENAI_API_KEY=
# ANTHROPIC_API_KEY=
# GEMINI_API_KEY=
```

`.env` and `.env.local` are git-ignored; `.env.example` is not.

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
