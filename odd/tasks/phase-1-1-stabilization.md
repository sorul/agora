# Phase 1.1 — Stabilization and reliability

## Objective

Fix the reliability, persistence, cost-accounting and frontend limitations
reported at the end of Phase 1, without adding product features and
without starting Phase 2.

## Scope (authorized: Phase 1.1 only)

Crash recovery at startup, accounting for interrupted LLM calls, strict
word limits, durable event ordering, WebSocket auto-reconnect, frontend
error lifecycle, `.env.example` handling. Out of scope: resume of
paused/interrupted debates, budget extension, history browser, RAG.

## Constraints

- Preserve public interfaces (REST/WS envelope, ports) and DB
  compatibility; schema changes only through new migrations.
- Phase 0/1 conventions; no new technologies or services; no paid calls.
- Do not rewrite history or merge. Branch `fix/phase-1-1-stabilization`
  stacked on `feat/phase-1-minimal-debate`. Delivery `single-pr`.

## Design decisions (writers may propose a simpler, equally robust
## alternative, but must justify it in Progress)

- **Call ledger (write-ahead)**: the metered client inserts one cost row
  per call (`call_id` unique) with status `pending` and the worst-case
  estimate *before* calling the provider, then updates the same row:
  `actual` (provider usage), `estimated` (call finished, usage missing),
  `incomplete` (cancelled, error, timeout or crash; conservative estimate
  = prompt tokens + tokens of output received so far). One row per call,
  updated in place, so no double counting. Budget totals count every
  status. Legacy rows map `estimated` flag → `estimated`, else `actual`.
- **Crash recovery**: at startup, before serving, every debate still
  `running` is reconciled in its own transaction: open round → cancelled,
  `pending` ledger rows → `incomplete`, status → new `interrupted` with
  reason `server_crash`; checkpoint state is read and compared with
  persisted interventions, mismatches are logged and recorded in the
  reason. No generation is resumed. Idempotent (only `running` rows).
- **Word limit**: prevention first (prompt states the limit; `max_tokens`
  has headroom so the provider does not cut mid-word) plus a streaming
  `WordLimiter` in the speak node that never emits beyond word N, stops
  consuming (closing) the stream once the limit is reached, and marks the
  intervention `truncated`. Streamed text == persisted text. Unicode-aware
  `\S+` words, Spanish punctuation kept attached.
- **Durable event ordering**: hi/lo allocation of per-debate `seq` backed
  by SQLite (reserve blocks, persist the high-water mark), so `seq` stays
  monotonic across restarts without one write per token. Interventions
  store the `seq` of their `intervention.completed` event. Tokens remain
  ephemeral.
- **Frontend**: bounded exponential backoff reconnect (single socket,
  cleanup on unmount/new debate, intentional close stops retries); fresh
  snapshot on reconnect; dedupe by `seq` and intervention id. Errors
  classified: connection (auto-cleared on recovery), terminal debate state
  (derived from status, not dismissable), noncritical (dismissable).
- **`.env.example`**: blocked by permission policy ("File is in a
  directory that is denied by your permission settings") for parent and
  writers. Not bypassed; documented with contents for manual creation.

## Tasks

- [x] T1 Write-ahead LLM call ledger + accounting statuses (migration).
- [x] T2 Word limit enforcement in streaming (+ `truncated` flag).
- [x] T3 Durable per-debate event sequence (hi/lo, migration).
- [x] T4 Startup crash recovery (`interrupted` status).
- [x] T5 Frontend auto-reconnect with bounded backoff + dedupe.
- [x] T6 Frontend error lifecycle (+ `interrupted` label, truncated and
      estimated-cost indicators).
- [x] T7 Docs update + `.env.example` blocker + full regression and
      FakeLLM end-to-end (incl. restart and stop).

## Checks

Backend: `poetry run pytest -q`, `ruff check .`, `ruff format --check .`,
`mypy`. Frontend: `npm run typecheck && npm test && npm run build &&
npm run lint`. Manual FakeLLM e2e via API and Vite proxy, including stop,
budget pause and kill -9 + restart.

## Route

Delegated direct: two sequential writers. WA = T1–T4 (backend), WB =
T5–T7 (frontend, docs, e2e).

## Progress / evidence

- `.env.example`: parent Write attempt denied (exact message above).
- T1 (WA, delegated writer): root cause — `MeteredLLMClient` only wrote a
  cost row when `StreamCompleted`/a response arrived; on cancel, error,
  timeout or early close it released the reservation and recorded
  nothing, and a crash mid-call left no trace. Fix: write-ahead `pending`
  row (unique `call_id`, worst case) before the provider call, updated in
  place to `actual`/`estimated`/`incomplete` (prompt + counted partial
  output); the guard is settled with the recorded cost (no leaked
  reservation, guard spend == ledger). Final ledger writes run in their
  own task awaited through `asyncio.shield` until done, so a (second)
  cancellation cannot skip them; the cancel is re-raised afterwards.
  Migration 3 adds `call_id` (legacy `legacy-<id>`, unique index) and
  `accounting_status` (legacy `estimated` flag → `estimated`, else
  `actual`). Port adds `save` (upsert) and `totals_by_status`; payloads
  add `actual_eur`, `estimated_eur`, `has_incomplete` (cost.updated and
  GET `costs`). RED: 9 new metered tests failing + 1 hanging (no ledger
  write on cancel); GREEN: 224 passed. Changed tests:
  `test_cancelled_stream_records_nothing...` replaced (behavior change:
  now recorded as incomplete), `test_failed_call_releases_reservation`
  → records prompt as incomplete, real-usage equality test pins the new
  `call_id`/status fields, runner stop test asserts the incomplete row.
  Commit `6cee2f7`.
- T2 (WA): root cause — the limit was only requested in the prompt and
  approximated through `max_tokens`; the speak node forwarded every delta
  and persisted `StreamCompleted.content`, so a verbose model exceeded it
  (or got cut mid-word by `max_tokens`). Fix: pure
  `orchestration/word_limit.WordLimiter` (`\S+` words, Unicode
  whitespace, punctuation attached, leading/trailing whitespace held
  back) filters deltas in the speak node; once word N+1 starts the node
  stops and closes the stream (T1 records it `incomplete` with partial
  output, or `actual` if usage already arrived) and marks the
  intervention `truncated`. Persisted content is the limiter's text, so
  streamed == persisted. Prevention: prompt states the limit (verified,
  `prompts.py`), `max_tokens` gets `AGORA_MAX_TOKENS_HEADROOM_FACTOR`
  (default 1.25). Migration 4 adds `interventions.truncated` (default 0).
  `FakeLLM(chunk_chars=n)` emits fixed-size deltas that split words.
  RED: 4 runner tests failing (no `truncated`, over-limit content,
  `max_tokens` 48); GREEN: 237 passed. Changed test: runner metadata test
  now expects `max_tokens == 60` (headroom). Commit `0b4b2e7`.
- T3 (WA): root cause — `EventBus._seq` lived in memory, so after a
  restart `seq` restarted at 1 and the snapshot cursor was 0 (RED: API
  restart test `assert 0 >= 73`). Fix: hi/lo allocation through a new
  `EventSequenceStore` port (`orchestration/events.py`), SQLite adapter
  `persistence/sqlite/event_sequence_store.py` on its own connection
  (atomic `INSERT … ON CONFLICT … RETURNING`), blocks of 256, per-debate
  `asyncio.Lock`; a fresh bus loads the persisted high water, so the first
  new `seq` and the snapshot cursor (`await bus.prepare()` before
  subscribing) are above everything emitted before. Emission stays
  atomic; `publish` may now suspend before emitting (block reservation),
  so the speak node updates `ctx.live`/`live.text` right *after* publish
  (justified deviation from "publish never awaits"; verified by a
  property test that fails with the old order). Interventions store the
  `seq` of their `intervention.completed` (`event_seq`, nullable; the
  payload omits it because the envelope `seq` is it). Migration 5:
  `debate_event_sequences` + `interventions.event_seq`. Tests: bus restart
  continuation, block reservation count, 2 concurrent debates, ordered
  concurrent publishers, durable store, API restart cursor, reconnect
  mid-debate without duplicates, legacy rows. GREEN: 247 passed. Changed
  test: migration idempotency table list gains `debate_event_sequences`.
  Commit `8ded967`.
- T4 (WA): root cause — only a clean shutdown records an outcome
  (`stopped`/`server_shutdown`); after `kill -9` the debate stayed
  `running` forever with a `running` round and (with T1) `pending` ledger
  rows (RED: API test `'running' == 'interrupted'`). Fix:
  `DebateStatus.INTERRUPTED`; `orchestration/recovery.py`
  (`RecoveryStore` port, `reconcile_interrupted_debates`) run in the app
  lifespan before serving; `persistence/sqlite/recovery_repository.py`
  does one transaction per debate guarded by `status = 'running'`
  (idempotent): running rounds → `cancelled`, pending rows →
  `incomplete` (keeping the worst case), status → `interrupted`. The
  checkpoint's `next_sequence` is compared with the max persisted
  sequence; a mismatch is logged (ids and numbers only) and the reason
  becomes `server_crash:checkpoint_mismatch` (else `server_crash`). A
  `debate.status` event with the Spanish message is published (it also
  advances the durable seq). Never resumes; `start` → `not_startable`.
  No migration needed (status is TEXT). Tests: abandoned mid-stream
  runner + fresh "process" on the same files, idempotency over
  running/finished/paused/created, not startable, API startup. GREEN:
  251 passed. Changed test helper: `is_final_status` accepts
  `interrupted`. Commit `68b61cb`.
  Manual evidence (WA): real uvicorn + FakeLLM, SIGKILL mid-stream.
  Before restart: DB `running`, ledger `[actual 1, pending 1]`, max seq
  38. After restart: `interrupted` / `server_crash`, rounds
  `['cancelled']`, 1 intervention kept, ledger `[actual 1, incomplete 1]`,
  `has_incomplete: True`, snapshot seq 257 > 38, WS `start` →
  `not_startable`. Verification: ruff/format/mypy clean, 251 pytest
  passed.
- T5 (WB, delegated writer; route: delegated direct, 2+ non-trivial
  files): root cause — `useDebateSocket` reconnected only once and only
  on close code 1013; any other drop (backend restart, network) left the
  UI `closed` with "recarga la página"; `send` silently dropped commands
  on a closed socket. Fix: deterministic backoff 500 ms ×2 capped at 10 s,
  8 attempts, then `lost` with a manual `retry`; backoff reset on each
  snapshot; `open` means "snapshot received"; one live socket (stale
  sockets detached, their events ignored by identity check); no retry on
  unmount, 4404 or terminal status (`finished`/`stopped`/`failed`/
  `interrupted`). Stop decision: *not queued* — a stop typed while
  disconnected may be stale once the snapshot arrives (debate finished,
  interrupted), so the hook surfaces `stop_not_sent` (cleared by the next
  snapshot) and the moderator presses stop again with fresh state.
  `start` returns whether it was sent; the container marks it sent only
  then, once per mount (no double start). Added `interrupted` to
  `DebateStatus` (needed for terminal detection; label 'Interrumpido').
  Shared `test/fakeWebSocket.ts`. RED: 13 of 22 new hook tests failing
  (no reconnect, no `retry`, stale events applied, stop sent on the stale
  socket, `start` returned undefined). GREEN: 53 passed; typecheck and
  lint clean. Changed test: container "reconnects once after 1013" →
  "reconnects with backoff and resyncs" (behavior change). Commit
  `9c2afb0`.
- T6 (WB, delegated direct): root cause — one `error` slot for every
  kind of problem, never cleared except by a snapshot and never
  dismissable; terminal states only explained when a reason/message
  existed; no `interrupted`/`server_crash` text; cost showed `total_eur`
  as if confirmed; `truncated` ignored. Fix: pure `debate/alerts.ts`
  classifies `connection` (reconnecting/lost, `stop_not_sent`; not
  dismissable, gone once a snapshot arrives), `blocking`
  (`debate_not_found`; not dismissable) and `notice` (rejected commands;
  'Cerrar' dispatches `dismissError`; also cleared by the next
  `debate.status` or snapshot). Terminal states stay derived from the
  status in the status bar, always explained (`STATUS_EXPLANATIONS`
  fallback), never dismissable. `reasonLabel` matches `server_crash*` by
  prefix. Costs: confirmed `actual_eur` first, `(estimado: …)` only when
  `estimated_eur` > 0, note 'Incluye llamadas interrumpidas con coste
  estimado' when `has_incomplete`. Truncated interventions show
  'Intervención recortada al límite de palabras'. Types mirror the new
  fields (`Costs.actual_eur/estimated_eur/has_incomplete`,
  `Intervention.truncated/event_seq`). RED: 13 failing tests + missing
  `alerts.ts` suite; GREEN: 80 passed; typecheck and lint clean. Commit
  `302829d`.
- T7 (WB, delegated direct; docs, no RED applicable — passive docs plus
  regression/e2e evidence): `docs/architecture.md` now covers the call
  ledger and statuses, word limiter, durable `seq` (hi/lo, gaps,
  restart cursor), startup recovery and `interrupted`, migrations 3–5,
  frontend reconnection and error model, `AGORA_MAX_TOKENS_HEADROOM_FACTOR`,
  updated limitations and the `.env.example` blocker with its verbatim
  content. README: reconnect/`interrupted` behaviour and pointer to the
  `.env.example` content. `git check-ignore -v .env .env.local` → both
  ignored (`.gitignore:2`, `:3`); `git check-ignore .env.example` → exit 1
  (not ignored).
  Regression: pytest 251 passed; ruff check/format clean; mypy clean (111
  files); frontend typecheck clean, 80 tests passed, build OK, oxlint
  clean.
  E2E (FakeLLM, uvicorn :8000, Vite :5173 proxy, delay 0.005 s, scratch
  data dir, Python websockets client on `ws://localhost:5173/ws/...`):
  1. Full (3 parties, 2 rounds): `finished`; 1 snapshot, 2 status, 2+2
     round, 7 started/7 completed, 269 tokens, 7 cost.updated; live `seq`
     strictly increasing and > snapshot; reasons opening 3, pending_reply
     2, balance 2; max 48 words ≤ 300; streamed == persisted for all 7.
     With `max_words=30`: 8 interventions, max 30 words, streamed ==
     persisted.
  2. Stop after 5 tokens: `stopped`/`moderator_stop`, 1
     `intervention.cancelled`, GET costs `has_incomplete: true`.
  3. Budget (`AGORA_FAKE_PRICE_USD_PER_1K_TOKENS=0.05`, `max_cost_eur`
     0.1): `paused`/`budget_exhausted`, total 0.057592 ≤ 0.1 (also 0.5 /
     0.001: paused before any spend, total 0).
  4. `kill -9` after 10 tokens, restart, reconnect via proxy: snapshot
     `interrupted`/`server_crash`, seq 257 > 13, rounds `['cancelled']`,
     `has_incomplete: true`, `start` → `not_startable`. A second run
     killed after 60 tokens: 1 completed intervention intact, unique ids,
     seq 257 > 66 (ledger had only `actual` rows: the server was ahead of
     the client, kill landed between calls — not a defect).
  All servers stopped afterwards.

## Next step

All tasks done. Human decisions: review of the branch, push and PR
(`single-pr`).
