# Phase 1 — Minimal multi-agent debate

## Objective

A minimal but functional debate: configurable fictional participants,
deterministic dynamic turns, LiteLLM behind `LLMClient`, WebSocket token
streaming, SQLite persistence, stop control, and a mandatory cost/budget
layer. Fully runnable and testable with `FakeLLM` and no API keys.

## Scope (authorized: Phase 1 only)

Out of scope: RAG/ingestion, Qdrant, embeddings, citations, fact-checker,
pause/resume, moderator interventions mid-debate, topic change, LLM
coordinator fallback, parallel openings, summaries, budget extension,
history browser, web search (Phases 2–6).

## Constraints

- Phase 0 conventions (2-space indent, single quotes, 80 cols, types,
  English code, Spanish UI/prompts). Do not rewrite Phase 0 commits.
- No real/paid LLM calls in tests or during development.
- Never log credentials.
- Fictional fixtures only: no real party names, no positions attributed to
  real parties. Debate mode is labelled as a simulation without
  documentary verification. No citations are generated.

## Design decisions

- **Branch**: `feat/phase-1-minimal-debate`, stacked on
  `feat/phase-0-foundations` (not merged). Delivery `single-pr`.
- **Config**: `DebateConfig.max_intervention_tokens` replaced by
  `max_words_per_intervention` (default 300); LLM `max_tokens` derived via
  a configurable words-to-tokens factor. `max_interventions_per_round`
  default 10. Migration rewrites stored config JSON.
- **Personas**: `Party` gains `description` and `is_fictional`;
  `Spokesperson` gains optional `model` override. UNIQUE(party_id) on
  spokespersons enforces one per party. Neutral fictional fixtures in a
  packaged JSON file, seeded idempotently at startup.
- **LLM backend**: `AGORA_LLM_BACKEND` = `fake` (default) | `litellm`;
  `AGORA_DEFAULT_MODEL`; per-spokesperson override. Composition root is
  the only place that builds an inner client.
- **Cost layer**: `MeteredLLMClient` implements `LLMClient`, wraps the
  inner client, and is the only client orchestration receives. Pricing
  port: LiteLLM price map (USD) + optional overrides; USD→EUR rate from
  settings. Before each call: worst-case estimate (prompt tokens +
  `max_tokens` output). If pricing is unknown or the estimate exceeds the
  remaining budget, raise `BudgetExceededError` → debate `paused` with
  reason. If usage is missing after a call, record the pre-call estimate
  flagged `estimated`. Fake backend priced at a configurable rate
  (default 0).
- **Coordinator**: pure, LLM-free, rule chain (`moderator_priority`,
  `pending_reply`, `balance`) returning a decision or `end_round`;
  extensible with an LLM fallback rule in Phase 5. Round 1 = openings
  (each participant once, sequential). Mentions are `@ACRONYM` tokens
  parsed from completed interventions; an addressed party gets a pending
  reply. Per-agent per-round cap prevents monopolies; no consecutive turns
  when alternatives exist. A round ends when the cap is reached, or when
  everyone has spoken and no replies are pending.
- **Orchestration**: the LangGraph graph (`select_speaker → speak →
  round_end`, thread id = debate id, explicit `recursion_limit`) runs in an
  asyncio task owned by a `DebateRunner`, independent of the WebSocket.
  Nodes publish events through an injected `EventSink`. Stopping cancels
  the task; a partial intervention is discarded (`intervention.cancelled`);
  status becomes `stopped`. Graph state stays JSON-only.
- **WebSocket**: REST `GET /api/parties`, `POST /api/debates`,
  `GET /api/debates/{id}`; WS `/ws/debates/{id}`. Client sends `start` and
  `stop`. Server envelope `{type, debate_id, intervention_id?, seq,
  payload}` with a monotonic per-debate `seq`. On (re)connect, persisted
  interventions are replayed before live events. Disconnecting never
  cancels the debate.

## Tasks

- [x] T1 Phase 0 cleanup: `.gitignore` covers `.env.*` (keeping
      `.env.example`); `.env.example` (BLOCKED: `.env*` writes denied).
- [x] T2 Domain + persistence: config change, personas, rounds,
      participants, debate status reason, cost records; migration 2;
      repositories; fictional fixtures + seeding.
- [x] T3 Cost layer: pricing port + LiteLLM price adapter, budget,
      `MeteredLLMClient`, cost repository.
- [x] T4 LiteLLM adapter (async, streaming, usage, timeout/API error/
      cancellation mapping, no credential logging) + composition factory.
- [x] T5 Deterministic coordinator + mention parsing.
- [x] T6 Orchestration: debate graph, Spanish prompts, `EventSink`,
      `DebateRunner` (start/stop/cancellation, budget pause).
- [x] T7 API: REST endpoints + WebSocket protocol, replay, event ordering,
      disconnects.
- [x] T8 Frontend: setup form, live debate view, status, costs, stop,
      simulation banner; Vitest tests.
- [x] T9 Documentation: architecture update, run guide, FakeLLM debate.

## Acceptance criteria

Definition of done in the Phase 1 brief: app starts in WSL2, frontend
talks to FastAPI, debate with 2+ fictional agents, dynamic turns,
streaming, persistence, limits, stop, budget guard, everything testable
with `FakeLLM`; backend and frontend checks pass; documented.

## Checks

`poetry run pytest -q`, `poetry run ruff check .`,
`poetry run ruff format --check .`, `poetry run mypy`;
`cd frontend && npm run typecheck && npm test && npm run build &&
npm run lint`; manual end-to-end FakeLLM debate over WebSocket.

## Route

Delegated direct: three sequential bounded writers (Writer trigger: many
non-trivial files): W1 = T1–T5, W2 = T6–T7, W3 = T8–T9.

## Progress / evidence

- T1 (inline in W1, mechanical): `02de5f8 chore: ignore all local env
  files`. `git check-ignore -v .env.local` -> `.gitignore:3:.env.*`;
  `git check-ignore .env.example` -> exit 1 (not ignored).
  `.env.example` BLOCKED: writes to `.env*` are denied by permission
  rules; left for the user.
- T2 (W1): commit `feat(persistence): store personas, participants,
  rounds and costs`. RED: collection `ImportError: cannot import name
  'Round'` and missing `persona_repository`. GREEN: `pytest -q` 87 passed;
  ruff/mypy clean. Wheel built to scratch contains
  `agora/personas/fixtures/fictional_parties.json`. Notes: participants
  live only in `debate_participants` (JSON column dropped in migration 2);
  unknown parties are rejected by `add()` (`UnknownPartyError`) rather
  than an FK, so legacy v1 rows migrate unchanged. Fixed a latent Phase 0
  bug: `open_database` left the `PRAGMA journal_mode` cursor open, which
  made a later `COMMIT` fail with "SQL statements in progress".
  Commit `d596527`.
- T3 (W1): commit `feat(billing): add metered LLM client with budget
  guard`. Added runtime dep `litellm` 1.109.1; `requires-python` narrowed
  to `>=3.12,<3.16` because litellm declares `<3.16` and Poetry could not
  resolve otherwise. litellm is imported only via
  `agora.llm.litellm_support`, which forces the bundled price map
  (`LITELLM_LOCAL_MODEL_COST_MAP=True`, no network at import) and silences
  its logging. `LLMResponse.usage` is now `TokenUsage | None`. RED:
  collection ImportErrors for `agora.billing.budget/metered/
  litellm_pricing`. GREEN: `pytest -q` 120 passed; ruff/mypy clean.
  Commit `7d74744`.
- T4 (W1): commit `feat(llm): add LiteLLM adapter and client factory`.
  Tests mock `litellm.acompletion` only (no network). Errors map to
  `agora.llm.errors` raised `from None` with safe messages; caplog and
  messages asserted free of the fake API key. RED: collection ImportError
  for `agora.llm.litellm_client`/`factory`. GREEN: `pytest -q` 148
  passed; ruff/mypy clean. Commit `2e49f0f`.
- T5 (W1): commit `feat(orchestration): add deterministic turn
  coordinator`. Pure package `agora.orchestration.coordinator` (frozen,
  JSON round-trippable Pydantic state). RED: collection ImportErrors for
  the package. GREEN: `pytest -q` 175 passed (includes a 500-case seeded
  random-mention termination test); ruff/mypy clean. Commit `dd154d2`.
- T6 (W2): commit `feat(orchestration): run dynamic debates with
  streaming and stop`. Graph `initialize -> select_speaker -> speak |
  end_round -> finish` with JSON-only state, thread id = debate id,
  `recursion_limit = rounds*(max_per_round*2+4)+10`. `EventBus` (per-debate
  seq, bounded queues, overflowing subscriber dropped), Spanish prompts,
  `DebateRunner` (one task and one private SQLite connection per debate;
  rollback before recording a stop/pause/failure). RED: collection
  `ModuleNotFoundError: agora.orchestration.runner`. GREEN: `pytest -q`
  189 passed; ruff/format/mypy clean. Found and fixed: a task cancelled
  before its first step skips its body, so `start` yields once after
  `create_task` (otherwise the connection leaked and pytest hung).
  Commit `6b2b555`.
- T7 (W2): commit `feat(api): expose debates over REST and WebSocket`.
  `GET /api/parties`, `GET /api/debates/defaults`, `POST /api/debates`
  (422 on <2/duplicate/unknown parties, invalid config, web search on),
  `GET /api/debates/{id}`; WS `/ws/debates/{id}` (subscribe, then
  `debate.snapshot` with `seq` cursor and live partial, then live events
  deduplicated by intervention id; `start`/`stop`; invalid message ->
  `error` with `seq: null`; unknown id -> error then close 4404; overflow
  -> close 1013). Request handlers share one connection and serialize the
  only write (debate creation) with a lock; runs use private connections.
  RED: 20 API tests failed (routes missing). GREEN: `pytest -q` 210 passed
  (4 consecutive runs); ruff/format/mypy clean. Manual uvicorn run
  (fake backend): 3 parties x 2 rounds finished with 6 interventions, 212
  tokens, strictly increasing seq; second debate stopped after 5 tokens ->
  `intervention.cancelled`, round 1 `cancelled`, 0 interventions stored.
  Also fixed: a start racing the final status now returns `not_startable`
  instead of `already_running`. Commit `7e52ca3`.
- T8 (W3, delegated): commit `feat(frontend): add debate setup and live
  streaming view`. Container/presentational split: `api/` (DTOs, REST
  client, `formatEur`), `debate/` (protocol union, pure reducer keyed by
  intervention id with seq cursor, `useDebateSocket`, label/view mapping),
  `components/` (presentational), `containers/` (setup, live debate).
  Vite proxies `/api` and `/ws` (`ws: true`). No new dependencies. RED:
  `Failed to resolve import "./debateReducer.ts"` (and the component and
  container modules). GREEN: `npm test` 29 passed; typecheck, build, lint
  (0 warnings) clean. Smoke through Vite port 5173: `GET /api/parties` and
  `POST /api/debates` proxied (201); WS via `ws://localhost:5173` ran a
  3-party x 2-round FakeLLM debate to `finished` (1 snapshot, 2 status,
  2 round.started/completed, 7 interventions, 269 tokens, 7 cost.updated).
  ~2.2k authored lines (about half tests and fixtures) exceed the 400-line
  heuristic; kept as one unit because the view is not usable in parts and
  delivery is `single-pr`. Commit `6d2570d`.
- T9 (W3, delegated): commit `docs: document Phase 1 architecture and
  local run`. `docs/architecture.md` rewritten for Phase 1 (flow, module
  map, cost layer, coordinator, orchestration, REST, WS protocol,
  settings, factual integrity, frontend, known limitations); new root
  `README.md` (install, run, UI and curl + WebSocket FakeLLM debate,
  checks). Passive docs: no RED applicable; structural readback and the
  documented commands were exercised in the T8 smoke run.

## Next step

Phase 1 tasks complete. Push/PR remain the user's decision.
`.env.example` remains BLOCKED for the user to add.
