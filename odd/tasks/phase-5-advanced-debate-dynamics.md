# Phase 5 — Advanced debate dynamics, hybrid memory and observability

## Objective

Make debates more natural, coherent and efficient while preserving human
moderation, documentary grounding and factual verification: hybrid
(deterministic-first) coordination, direct challenges and reply requests,
hybrid conversational memory, parallel openings, repetition detection,
token/cost optimization and local observability. No Phase 6.

## Priorities

1. Factual accuracy and documentary fidelity. 2. Natural interactions.
3. Moderator control. 4. Efficient context/tokens. 5. Reliable execution
and persistence. 6. Diagnostic transparency.

## Decisions (user, 2026-11-20)

- Coordinator keeps its deterministic rule chain (`moderator_priority`,
  `pending_reply`, `opening`, `balance` + guards); Phase 5 adds
  challenge / reply-request rules and an `LLMFallbackRule` at the end.
- The LLM coordinator runs ONLY on real ambiguity between valid
  candidates where a semantic choice adds value; never merely because no
  earlier rule selected a speaker.
- `memory_recent_interventions`, `memory_summary_enabled` and
  `parallel_openings` stay in `DebateConfig` with their current names.
  Global knobs go to `Settings` (`AGORA_*`).
- `AGORA_COORDINATOR_MODEL` and `AGORA_SUMMARY_MODEL`, falling back to
  the debate model (same pattern as `AGORA_FACT_CHECK_MODEL`).
- Hybrid memory per prompt section 6 (last N full + incremental
  structured LLM summary via `MeteredLLMClient`). Summaries keep
  references to original intervention ids and separate documented
  facts, contradicted claims, opinions and unverified information; they
  never become independent evidence.
- Parallel openings: reserve the aggregate budget before starting,
  isolate streams, persist in deterministic (configured) order, protect
  SQLite against concurrent access.
- `.env.example` is user-owned: new variables are reported for manual
  insertion.

## Constraints

- Preserve architecture, REST/WS envelopes (additive), persistence
  formats, Phase 4.x behaviour; historical debates and checkpoints stay
  readable.
- All LLM calls through `MeteredLLMClient` + `BudgetGuard`; tests use
  FakeLLM only; no paid calls; no remote embeddings; no telemetry;
  `web_search_enabled` stays rejected.
- Python 2 spaces, single quotes, typed, ≤80 cols; UI and prompts in
  Spanish; code/docs English. No new dependencies unless unavoidable.
- `references/`, `.env*`, `.atl/` never staged by workers.
- Branch `feat/phase-5-advanced-debate-dynamics` from `main` (da2ea15).
  Delivery `single-pr` (same as prior phases). RDD off (global).

## Tasks

- [x] **T1 Structured logging + diagnostic event trace** — JSON log
  formatter, non-blocking queue handler, rotation/retention, configurable
  level/dir, redaction of secrets, correlation ids via contextvars;
  migration 18 for a separate diagnostic event table (operational
  trace, not the transcript) + fail-safe writer. Route: delegated
  (writer trigger: 2+ non-trivial files). Commit `9094cda`.
- [x] **T2 LLM diagnostics + role models** — `llm_call_id`, model,
  provider, tokens, estimated/actual cost, latency, timeouts,
  cancellations, retries, cache hits logged from the metered client;
  `AGORA_COORDINATOR_MODEL` / `AGORA_SUMMARY_MODEL` resolution; new
  purposes `coordination` and `summary`. Route: delegated (writer
  trigger: 2+ non-trivial files). Commit `1cc4f29`.
- [x] **T3 Direct challenges and reply requests** — structured mention
  intents (challenge, clarification, question, reply request) linked to
  target intervention ids; target validation; persisted challenges with
  resolution state across rounds and pause/resume; deterministic
  coordinator rules with anti-loop and anti-monopolization; repeated
  requests never grant extra turns. Route: delegated (writer trigger:
  2+ non-trivial files). Commit `b9f6ec8`.
- [x] **T4 Hybrid coordinator LLM fallback** — ambiguity detector,
  structured response validated against eligible ids, timeout and
  deterministic fallback, metered calls, persisted operational
  decisions with explainable reasons, coordinator diagnostics; T3
  leftover: pending challenges expire when the debate finishes.
  Route: delegated (writer trigger: 2+ non-trivial files). Commits
  `83fa246` (finish expiry), `1675569` (hybrid coordinator).
- [x] **T5 Hybrid memory summaries** — incremental structured summary of
  interventions older than the recent window, epistemic categories,
  intervention references, validation (no invented ids/citations),
  malformed-summary fallback, bounded size, versions persisted, restart
  recovery, memory diagnostics. Route: delegated (writer trigger: 2+
  non-trivial files). Commit `5fad0c3`.
- [x] **T6 Parallel openings** — concurrency limit, aggregate budget
  reservation, shared context snapshot, multiple live interventions with
  isolated streams, deterministic persistence order under a lock,
  cancellation / partial failure / pause-stop. Route: delegated (writer
  trigger: 2+ non-trivial files). Commit `591b582`.
- [x] **T7 Repetition and circularity detection** — deterministic
  n-gram + local embedding similarity, configurable thresholds,
  clarification / new-evidence exemptions, circular exchange and
  repeated-challenge detection, coordinator redirection, warnings and
  logged reasons; never alters published text. Accepted change: the
  `party_reaction` ambiguity signal is removed. Route: delegated (writer
  trigger: 2+ non-trivial files). Commits `b39c3cd` (party_reaction
  correction), `58b03b8` (repetition detection).
- [x] **T8 Token optimization + RAG/verification/memory diagnostics** —
  retrieval cache, avoid re-verifying unchanged claims, bounded
  contexts, token/cost statistics; RAG and verification diagnostics.
  Route: delegated (writer trigger: 2+ non-trivial files). Commits
  `14aee47` (retrieval cache + RAG diagnostics), `42ee338` (extraction
  cache, verification/usage diagnostics, prompt sizes, bounded contexts).
- [x] **T9 Frontend** — challenge targets, pending replies, repetition /
  unresolved warnings, lightweight moderator diagnostics view (tokens,
  cost by participant and system agent, coordinator decisions,
  warnings) + backing endpoint. Route: delegated (writer trigger: 2+
  non-trivial files). Commits `f91a62a` (diagnostics endpoint +
  repetition flags on interventions), `f233b05` (frontend).
- [x] **T10 E2E FakeLLM scenarios, regression, docs, close** — full
  backend + frontend suites, architecture.md, final report.
  Route: delegated (preparation trigger: e2e scenarios over many
  modules). Commits: see [Close](#close).

## Acceptance criteria

Prompt section 18 (definition of done), points 1–18.

## Checks

`poetry run pytest -q tests`, `poetry run ruff check .`,
`poetry run ruff format --check .`, `poetry run mypy`; in `frontend/`:
`npm test`, `npm run typecheck`, `npm run lint`, `npm run build`.

## Delivery forecast

Roughly 5–7k authored changed lines over 10 work-unit commits (one or
more per task). Strategy `single-pr`, as in phases 4–4.2.

## Progress

Branch created; mapping done (coordinator, memory, metered client,
SQLite, logging, frontend). T1 done (`9094cda`). T2 done (`1cc4f29`).
T3 done (`b9f6ec8`). T4 done (`83fa246`, `1675569`). T5 done.
T6 done (`591b582`). T7 done (`b39c3cd`, `58b03b8`). T8 done (`14aee47`, `42ee338`).
T9 done (`f91a62a`, `f233b05`). T10 done. Phase 5 is closed.

### T1 evidence

- Test-first: new tests failed at collection (ImportError) before the
  implementation, then passed.
- `poetry run pytest -q tests`: 1189 passed, 2 skipped.
- `poetry run ruff check .` / `ruff format --check .`: clean.
- `poetry run mypy`: no issues (250 files).
- Design: `agora.observability` (JSON formatter, `DroppingQueueHandler`
  + `QueueListener`, size rotation, redaction, contextvar ids);
  `configure_logging` runs first in the lifespan, `shutdown_logging`
  last. Trace table `debate_trace_events` (migration 18); each run's
  `TraceRecorder` writes on its own lazily opened connection (commit per
  event), never on the run connection, so it cannot touch an open
  `transaction` block; every store error is logged and dropped.
  Integrated kinds: `speaker_selected`, `budget_paused`,
  `execution_failed`. RDD off: no native review.

### T2 evidence

- Test-first: new tests failed (ImportError / missing resolver /
  missing cache-hit event) before the implementation, then passed.
- `poetry run pytest -q tests`: 1210 passed, 2 skipped; ruff check /
  format clean; mypy: no issues (253 files).
- Known flake (pre-existing, reproduced on the base without T2 changes,
  1 of 4 runs of `tests/api`): a WebSocket test occasionally hangs in
  `tests/api/helpers.py::read_until` (seen in
  `test_moderator_commands.py::test_a_matching_expected_status_is_accepted`);
  reruns pass.
- Design: the ledger `call_id` is the `llm_call_id` (generated before
  `_open`, bound in contextvars for `complete`; around metered steps
  only for `stream`). Events `llm.call.started/completed/failed/
  timeout/cancelled` + `llm.cache.hit` (verification cache) on logger
  `agora.llm.calls`; `attempts` is always 1 (adapters do not retry).
  Migration 19 adds nullable `cost_records.latency_ms`: justified since
  the T9 view needs latency per agent/purpose from SQLite, not logs.
  `SqliteCostRepository.usage_stats` aggregates per (agent, purpose).
  `resolve_role_model(role, debate_model, settings)` in the catalog;
  `agora.billing.attribution` lists purposes and system agent ids (no
  validation added: the metered client had no allowlist).
- Pending: `orchestration/runner.py:926` still resolves the fact-check
  profile inline (`profile_for(settings.fact_check_model or profile.id)`,
  behaviourally identical); runner.py was outside T2's edit surface, so
  the swap to `resolve_role_model('fact_check', ...)` is left for T4/T5.
- RDD off: no native review.

### T3 evidence

- Test-first: `tests/orchestration/test_challenges.py` failed at
  collection (ImportError: `load_challenges`) before the graph/runner/API
  wiring, then passed; the pure coordinator/intent tests were written
  alongside the coordinator change.
- `poetry run pytest -q tests`: 1250 passed, 2 skipped; ruff check /
  format clean; mypy: no issues (261 files). The known WebSocket flake
  did not occur.
- Design: `classify_mentions` (sentence cues, accent/case-insensitive;
  precedence reply_request > clarification > question > challenge).
  Migration 20 `challenges`; `SqliteChallengeRepository` (no-commit
  writes with `RETURNING`). The turn's transaction resolves then inserts
  (`DebateContext.persist_intervention`); expiry runs in a short
  transaction at `begin_round` before `round.started`; topic changes
  drop every pending row in `_store_moderation`'s transaction (kept
  simple). The coordinator reads pending rows before every decision
  (`challenge_tracking`), so pause/resume/restart need no checkpoint
  data; `_replay` rebuilds the anti-loop pair count and used reply
  requests from `resolved_by_intervention_id`. `pending_reply` keeps its
  reason name (now challenge-driven); new `ReplyRequestRule`
  (`reply_request`). A turn answers the oldest source's challenges plus
  those of every source it mentions; a requester's turn consumes its
  reply requests whichever rule picked it. Without a challenge
  repository (bare `DebateContext` in tests) Phase 1 behaviour is kept.
- T2 leftover fixed: the runner resolves the fact-checker with
  `resolve_role_model('fact_check', ...)` (spy test).
- RDD off: no native review.

### T4 evidence

- Test-first: partial. The pure ambiguity tests, the LLM call unit tests
  and the e2e tests were written alongside the implementation, not run
  RED first; four existing tests failed after the change (expected
  behaviour changes: coordination calls counted as requests/costs, the
  renamed `coordinator.decision` log event, a challenge left pending at
  the end now expired) and were updated.
- `poetry run pytest -q tests`: 1288 passed, 2 skipped; ruff check /
  format clean; mypy: no issues (267 files). The known WebSocket flake
  did not occur.
- Design: `explain(state)` (rule, deferred rules, eligible) backs
  `decide`. `coordinator.ambiguity` (pure): balance chose, ≥2 guarded
  candidates tie on turns this round (cap, no-consecutive, pair cap with
  the last speaker), and a value signal (`party_reaction`,
  `answered_challenge`, `open_contradiction`, `topic_changed`). No
  `LLMFallbackRule` in the chain: it would only run when nobody may
  speak; the hook sits on balance's outcome, `select_speaker` asks the
  LLM outside the transcript lock (`orchestration.hybrid_coordinator`)
  and finalizes `balance_llm` + `note` (`selection_note` in
  `intervention.started`, additive). Strict JSON validated against the
  candidates; `llm_rejected:*` / `llm_failed:*` / `llm_skipped:*` keep
  the balance choice; `CancelledError` is never caught. Per-round cap in
  `CoordinatorState.llm_calls` (reset per round; a resumed round counts
  from zero). Trace: extended `speaker_selected` payload (no new table);
  `SqliteTraceRepository.list_coordinator_decisions`. The metered client
  adopts a caller `metadata['llm_call_id']` (32 hex) so the trace links
  the cost row. Fake: `FakeCoordinatorResponder` picks the first listed
  candidate (= the deterministic choice) so offline debates keep their
  order; modes for tests; `FakeLLM(delay_for=…)`.
- Finish expiry lives in `SqliteDebateRepository.update_status`
  (`expire_on_finish`, same commit as `finished`, every finish path),
  not in the `ChallengeRepository` port: `src/agora/debate/ports.py` was
  outside the edit surface. `DebateContext.set_status` announces them.
- Log event `speaker_selected` renamed to `coordinator.decision` (also
  logged for ended rounds).
- RDD off: no native review.

### T5 evidence

- Test-first: not followed strictly. The implementation was written
  first; the new tests (`tests/orchestration/test_memory_summary.py`,
  `test_hybrid_memory.py`, `tests/persistence/test_memory_summary_repository.py`,
  the v21 migration test) were then run and drove fixes (the fake
  `oversize` mode never reached `over_limit`; a debate of 2 parties had
  fewer turns than assumed; summary rules were added for excerpts-only
  sections).
- Design: `agora.debate.summaries` (frozen schema, record, port in
  `debate/ports.py`); `orchestration.summary` (pure: `ground_facts`
  from rows, `parse_draft`, `ground_draft` + `enforce_category`, `fit`
  with one trim, Spanish rendering, incremental summarizer prompt);
  `orchestration.memory_keeper.MemoryKeeper` (update at the start of
  `select_speaker`, outside the transcript lock; digest in `speak`).
  Migration 21 `memory_summaries` (every attempt is a version; rejected
  rows keep no content). The batch threshold counts from the last
  version of any status, so a rejected batch is not retried each turn;
  the input restarts from the last valid version. Older turns without a
  valid summary fall back to bounded transcript excerpts. Deterministic
  sections are rebuilt from current rows when rendered and stored
  categories are re-checked (only downgrades). New settings
  `AGORA_MEMORY_SUMMARY_BATCH`, `_MAX_CHARS`, `_TIMEOUT_SECONDS`
  (the timeout was not in the brief; added so a hung summarizer cannot
  stall a turn). No REST/WS change.
- RDD off: no native review.

### T6 evidence

- Test-first: partial. `tests/billing/test_budget_holds.py` failed at
  collection (ImportError: `BUDGET_HOLD_METADATA`) before the budget
  holds, then passed. The graph batch was implemented first; then
  `tests/orchestration/test_parallel_openings.py` (12 tests) drove two
  fixes: `database is locked` from cost reads/writes interleaving on the
  run connection (the lock now covers every cost statement, reads
  included), and a fourth opener starting during a pause (the ordered
  wait is now shielded so every call is cancelled at once). The Vitest
  case failed against the old reducer, then passed.
- `parallel_openings` defaults to `true`, so existing tests asserting
  sequential streams (no interleaving, "cut the 2nd turn", single
  `intervention.cancelled`, exact turn order) now pass
  `parallel_openings=False` explicitly (27 tests plus the
  `test_recovery.add_debate` and `test_hybrid_coordination.run`
  helpers); `test_defaults_expose_the_debate_config` lists the new
  `parallel_openings` output field.
- Design: `orchestration.parallel_openings` (`opening_batch`,
  `BatchHolds`, `log_batch`); `graph.speak` split into `_prepare_turn` /
  `_stream_turn` / `_persist_turn`, batch in `_parallel_openings` /
  `_run_batch`. `BudgetGuard.reserve_batch` / `reserve(hold=)` /
  `release_hold`; `MeteredLLMClient.estimate` and
  `metadata['budget_hold']`. `DebateContext.lives` (+ `live` property,
  `take_lives`), `write_lock`, `max_parallel_llm_calls`,
  `opening_batch_attempted` (one batch per run: no retry loop).
  `SqliteCostRepository(lock=)`. Event bus `seq` allocation verified
  safe under concurrency (no change). Additive API: WS snapshot
  `live_interventions`, `config.parallel_openings` in/out, cancel reason
  `execution_failed`, trace kind `openings_batch`. Budget fallback reuses
  the selected speaker's prepared turn; the other openers' retrieval
  logs from that preparation stay (documented cost of the snapshot).
  A failed opener leaves a sequence gap.
- `poetry run pytest -q tests`: 1343 passed, 2 skipped; ruff check /
  format clean; mypy: no issues (278 files); frontend: 349 Vitest
  passed, typecheck and lint clean. The known WebSocket flake did not
  occur.
- RDD off: no native review.

### T7 evidence

- Accepted change (orchestrator decision, user condition "real
  ambiguity + value"): `party_reaction` is no longer an ambiguity value
  signal ("a party already spoke this round" held at almost every turn).
  Remaining: `answered_challenge`, `open_contradiction`,
  `topic_changed`, new `repetition`. The hybrid e2e run moved to four
  parties / four turns so its tie carries `answered_challenge`.
- Test-first: not followed strictly. The ambiguity change was made
  first and the old test failed as expected, then tests were updated.
  The repetition implementation was written before its tests; they
  passed on the first run, so one meaningful-change test was tightened
  (it did not reach the exemption) and the deprioritization e2e test
  was checked by mutation (removing the flag from the balance key makes
  it fail).
- Calibration (offline, cached `multilingual-e5-small` in `data/models`,
  `HF_HUB_OFFLINE=1`, nothing downloaded): Spanish paraphrases
  0.967-0.977, different arguments on the same topic 0.876-0.908;
  default `AGORA_REPETITION_SIMILARITY_THRESHOLD=0.94`.
- Design: `orchestration.repetition` (pure helpers + async check with an
  injected embed callable and per-run cache by intervention id);
  `agora.debate.repetition` (flag model); migration 22
  `repetition_flags`; `ChallengeRepository.drop`;
  `RetrievalService.embed_passages` (tiny hook in `knowledge/`). Only
  documentary debates embed (their knowledge runtime is already in use);
  simulation debates use lexical signals, so a check never loads a model
  by itself. `_persist_turn` returns the stored turn; `_check_repetition`
  runs after it (sequential and after each parallel opening, outside the
  batch's lock), writes under `write_lock`, then publishes
  `intervention.flagged`, trace `repetition`, log `repetition.detected`.
  Coordinator: `repetition_flagged` (balance key after turns this round,
  cleared by the party's next turn), `circular_pairs` (`pair_capped`,
  reset per round), both rebuilt in `_replay`. Any flag kind marks the
  party (also `repeated_challenge`). Prompt note in Spanish names the
  turn number, never quotes it.
- Not covered by an e2e test: circular exchange on a full run (covered
  by pure detector + coordinator tests) and `_replay` rebuilding the
  repetition state on resume.
- `poetry run pytest -q tests`: 1380 passed, 2 skipped; ruff check /
  format clean; mypy: no issues (285 files). The known WebSocket flake
  did not occur. Detection is on by default and no pre-existing test
  needed to disable it.
- RDD off: no native review.

### T8 evidence

- Test-first: not followed. The implementation was written first, then
  the tests (retrieval cache, RAG diagnostics, extraction cache,
  verification diagnostics, bounded contexts, prompt sizes, stats);
  they drove fixes: duck-typed retrieval fakes lacked `own_limit` /
  `corpus_version` (the cache and quota now apply only to the real
  `RetrievalService`), and a pre-existing T5 bug where
  `render_excerpts` counted a left-out long turn twice in `truncations`.
  The prompt-size baseline first moved with prompt changes because the
  fake's turn text is seeded by the prompt; the measurement now uses a
  prompt-independent seed.
- Prompt sizes (calls, total chars, largest; chars/4 ≈ tokens), 2-party
  documentary FakeLLM fixture, before → after: intervention
  9/55176/7679 → 9/54960/7607; claim_extraction 3/8939/3063 (=);
  fact_check 3/10098/3366 (=); summary 1/3368/3368 (=); coordination
  1/1885/1885 (=). Savings come mostly from skipped calls/embeddings.
- Design: `knowledge.cache.RetrievalCache` per run (query-vector LRU by
  exact text + report LRU keyed by service, `corpus_version`, kind,
  party, query, filters, limit); `QdrantVectorIndex.version` bumped per
  upsert/delete (`VersionedIndex`); `RetrievalService.search*(vector=)`
  and `embed_query`; `RetrievalReport.empty_reason` / `cache_hit`.
  `rag.retrieval` log + `retrieval` trace in `retrieve_evidence`
  (reasons `no_index`, `no_documents`, `below_min_score`,
  `filtered_out`). Migration 23 `claim_extraction_cache` (key: sha256
  of the exact extraction prompt + extraction model + `PROMPT_VERSION`;
  `ExtractionCache` port on `SqliteVerificationRepository`).
  `verification_cache` confirmed to key claim text + kind + target +
  model + prompt version + evidence fingerprints (unchanged). The
  fact-checker passes its own `llm_call_id`s; `RoundDiagnostics` feeds
  `verification.round` + `verification` trace (also on failure).
  `AGORA_CLAIM_EXTRACTION_MODEL` (role `claim_extraction`, falls back to
  the fact-check model). Summary «Fuentes citadas» groups turns per
  file. `load_usage_diagnostics` (api/queries) + `cache_counters`
  (trace repository) ready for T9. Not done (quality): sharing passages
  across claims in the verification prompt.
- Retrieval-cache hit rate in ordinary turns is low (each turn's query
  includes the latest intervention); the main wins are one embedding
  per text across party quotas and filtered/global claim searches.
- `poetry run pytest -q tests`: 1406 passed, 2 skipped (WebSocket flake
  did not occur); ruff check / format clean; mypy: no issues (292
  files). `14aee47` checked alone in a worktree: focused tests (167
  passed) and mypy clean.
- RDD off: no native review.

### T9 evidence

- Test-first: partial. Backend: the trace-repository tests
  (`list_coordinator_decisions(limit=)`, `list_warnings`) and
  `tests/api/test_diagnostics_api.py` failed before the implementation,
  then passed. Frontend: the reducer tests (challenges, flags) failed
  before the reducer change (5 of 6), then passed; the component and
  container tests were written after the components and passed first
  run.
- Design: `GET /api/debates/{id}/diagnostics` (`DebateDiagnosticsOut`,
  `api.queries.load_diagnostics`) = `load_usage_diagnostics` (usage per
  agent/purpose with `system_agent`, `by_purpose`, new `total`, cost as
  decimal strings) + cache counters + latest 50 coordinator decisions +
  latest 50 warnings (`SqliteTraceRepository.list_warnings`: SQL filter
  on trace kind and payload; only whitelisted fields copied, strings cut
  at 200 chars; test asserts an extra `prompt` payload field never
  leaks). Accepted addition (not in the brief): REST/snapshot
  interventions carry `repetition_flags` (additive), since flags were
  only live and badges would vanish on reload.
- Frontend: challenges are not in the snapshot, so `DebateContainer`
  fetches `GET …/challenges` on every (re)connect; the reducer merges by
  id (settled entries are final) and keeps them across same-debate
  snapshots. Cards: challenge chips (kind + target party badge),
  «Responde a @SIGLAS» link, repetition badges with Spanish tooltip,
  muted `selection_note` on live cards. `PendingReplies` hidden when
  empty. `DiagnosticsContainer` collapsed after the transcript, fetch on
  open / «Actualizar» / `costs.total_eur` change. Reducer now returns
  the state for unhandled event types (previously an unknown type that
  slipped past the parser would have produced a broken state).
- `poetry run pytest -q tests`: 1410 passed, 2 skipped (WebSocket flake
  did not occur); ruff check / format clean; mypy: no issues (293
  files). Frontend: 365 Vitest passed; typecheck, lint (oxlint) and
  build clean.
- RDD off: no native review.

### T10 evidence

- Gaps closed with tests (no source change was needed; no bug found):
  `tests/orchestration/test_phase5_e2e.py` — circular exchange on a full
  run (detector → `circular_exchange` flag persisted and traced → the
  coordinator state after the flagged turn caps the pair; an injected
  A↔B challenge no longer wins `pending_reply`, a C→B one does);
  `_replay` rebuilds the circular pair after a mid-round pause/resume
  and the flagged-party mark after a between-rounds pause, both with
  the same runner and after a restart (new runner + recovery). Mutation
  check: disabling the repetition block in `_replay` fails all three
  replay tests.
- `tests/integration/test_phase5_dynamics.py`: full documentary
  scenario over the real app (REST + WS), historical compatibility
  (DB downgraded to v17, schema equal to a fresh v17, checkpoints
  stripped of Phase 5 coordinator fields, upgrade, identical REST
  history, resume to `finished`), litellm adapter guard (autouse in
  both files: constructing or calling `LiteLLMClient` fails).
- Test-first: not applicable as RED/GREEN (tests over existing
  behaviour); they passed once the scenario scripts were right. Probes
  fixed test setup only (budget too low for the priced fake, re-upload
  of programmes).
- Follow-up (parent spot check): the full-scenario e2e test failed
  about 1 run in 10 (`{agent ids of repetition flags} == {A}` got
  Podemos too). Root cause: test nondeterminism, not a product bug. The
  turn prompts legitimately carry random uuid4 intervention ids (memory
  summary references `id=…`, claim refs `V-…` derived from them) and
  `SpanishDebateResponder` seeds its text with a hash of the whole last
  message, so unscripted turns said different things on every run
  (another party could ask a question, change who answers whom, and
  sometimes produce a near duplicate). Parallel-opening request order
  was checked and is stable across runs; the shared snapshot is not
  involved. Fix: every intervention in the scenario is scripted (A's
  repeated question, C's opening question, D's reply request, otherwise
  distinct cited arguments); the test now pins the exact speaker order
  and selection reasons and checks every `balance_llm` tie (two) against
  the diagnostics and the coordinator's call count. 20/20 consecutive
  runs passed; both Phase 5 e2e files 10/10.
- Finding: trace kinds `moderator_command` and `topic_changed` are
  declared but never written (already stated in the docs' «Written
  today»); recorded as a known limitation, not fixed.
- Docs: architecture.md title, Phase 5 overview table, module map,
  attribution purposes, «Data stored before 18–23», known limitations,
  `.env.example` note, deferred table (Phase 6 only).
- RDD off: no native review.

## Close

Phase 5 is closed. Phase 6 requires explicit authorization. Push, PR
and merge remain the user's decisions.

### Implemented capabilities

| Capability | Summary |
|------------|---------|
| Observability | JSON logs (queue, rotation, redaction, correlation ids), per-call LLM diagnostics, `debate_trace_events` |
| Direct challenges | `challenge` / `question` / `clarification` / `reply_request` from `@ACRONYM` mentions, target validation, resolution, expiry, drop on topic change |
| Hybrid coordinator | Deterministic chain first; the model only breaks real balance ties with a value signal |
| Hybrid memory | Last N turns in full + incremental structured summary with references and epistemic categories |
| Parallel openings | Round-1 openings stream concurrently under an aggregate budget hold, persisted in configured order |
| Anti-repetition | Exact / near duplicate / circular exchange / repeated challenge flags, no LLM call |
| Token optimization | Retrieval cache, claim-extraction cache, bounded contexts |
| Diagnostics | `GET /api/debates/{id}/diagnostics`, `repetition_flags` on interventions, frontend panel |

### Architecture changes

New modules: `agora.observability`, `billing.attribution`,
`debate.challenges` / `summaries` / `repetition`, `knowledge.cache`,
`llm.fake_coordinator` / `fake_summary`, `orchestration.challenges` /
`hybrid_coordinator` / `memory_keeper` / `summary` /
`parallel_openings` / `repetition`, `coordinator.ambiguity`, four SQLite
repositories (challenge, memory summary, repetition flag, trace).
`graph.speak` split into prepare / stream / persist. REST, WS and the
graph state are additive only.

### Hybrid coordinator behaviour

Rule chain `moderator_priority`, `pending_reply` (challenge-driven),
`reply_request`, `opening`, `balance`. When balance chooses and ≥ 2
guarded candidates tie on turns with a value signal
(`answered_challenge`, `open_contradiction`, `topic_changed`,
`repetition`), the coordinator model gets strict JSON validated against
the candidates; reason `balance_llm` + note. Rejected / failed /
skipped (`disabled`, `call_cap`, timeout) keeps the balance choice.
Max `AGORA_COORDINATOR_MAX_CALLS_PER_ROUND` per round.

### Memory design and token savings

Older turns beyond `memory_recent_interventions` are summarized every
`AGORA_MEMORY_SUMMARY_BATCH` turns into a versioned, validated summary
(no invented ids or citations, never evidence), bounded by
`AGORA_MEMORY_SUMMARY_MAX_CHARS`; a rejected version falls back to
bounded excerpts. On the e2e fixture (4 parties, 10 turns, recent
window 2) the summaries replace the full older transcript in later
turn prompts; T8 measured the remaining savings mostly in skipped
calls/embeddings (intervention prompts 55176 → 54960 chars on the
2-party fixture).

### Parallel execution design

Shared prepared snapshot per opener, `BudgetGuard.reserve_batch` (all
or nothing), semaphore `AGORA_MAX_PARALLEL_LLM_CALLS`, isolated streams
by intervention id, ordered persistence under `write_lock` (also every
cost statement), one batch per run, pause/stop cancels every call.

### Anti-repetition

Lexical (normalized exact, word 3-gram Jaccard) + local embedding
cosine (documentary debates only); exemptions for new evidence,
clarifications and meaningful change. Flags never alter text: they
deprioritize the party in balance, cap a circular pair for the round,
drop a repeated challenge, add a Spanish prompt note.

### Observability architecture

Logs: `agora.*` loggers → queue → rotated JSON file (+ optional JSON
console), redacted, contextvar ids (debate, round, agent, intervention,
`llm_call_id`). Trace: fail-safe `TraceRecorder` on its own connection
(one commit per event; errors logged and dropped). Read side:
`load_diagnostics` (usage from the ledger, cache counters, latest 50
decisions and warnings).

### Migrations 18–23

| # | Change |
|---|--------|
| 18 | `debate_trace_events` |
| 19 | `cost_records.latency_ms` |
| 20 | `challenges` |
| 21 | `memory_summaries` |
| 22 | `repetition_flags` |
| 23 | `claim_extraction_cache` |

All additive; pre-Phase-5 data and checkpoints stay readable (covered
end to end).

### Test and integration results (close, after the e2e determinism fix)

| Check | Result |
|-------|--------|
| `timeout 900 poetry run pytest -q tests -o faulthandler_timeout=60` | 1418 passed, 2 skipped (141 s); WebSocket flake did not occur |
| Full-scenario e2e test, 20 consecutive runs | 20 passed |
| `poetry run ruff check .` / `ruff format --check .` | clean (309 files formatted) |
| `poetry run mypy` | no issues (295 files) |
| `npm test` | 365 passed (20 files) |
| `npm run typecheck` / `lint` / `build` | clean / clean / built |

Phase 5 grew the backend suite from 1189 (T1 baseline) to 1418 and the
frontend from 349 (T6) to 365.

### Performance and cost measurements (FakeLLM)

Measured on the probe run of the e2e fixture before its turns were
fully scripted (4 parties, 2 rounds × 6, documentary, recent window 2,
summary batch 2, `AGORA_FAKE_PRICE_USD_PER_1K_TOKENS=0.005`; one hybrid
tie in that run, two in the scripted test):

| Purpose (agent) | Calls | Prompt tok | Completion tok | Cost EUR |
|-----------------|-------|-----------|----------------|----------|
| intervention (parties) | 10 | 11555 | 320 | 0.054625 |
| summary (summarizer) | 4 | 1439 | 464 | 0.0087538 |
| claim_extraction (fact_checker) | 2 | 862 | 180 | 0.0047932 |
| fact_check (fact_checker) | 1 | 649 | 16 | 0.003059 |
| coordination (coordinator) | 1 | 246 | 12 | 0.0011868 |
| total | 18 | 14751 | 992 | 0.0724178 |

System roles cost ≈ 25 % of the total on this fixture (summary 12 %,
fact-check 11 %, coordination 1.6 %). Retrieval: 10 searches, 0 cache
hits; verification: 2 attempts, 0 cache hits (fresh fixture). T8 prompt
sizes (2-party fixture): intervention 9 calls / 54960 chars,
claim_extraction 3 / 8939, fact_check 3 / 10098, summary 1 / 3368,
coordination 1 / 1885.

### Known limitations

- A failed parallel opener leaves a sequence gap.
- Retrieval logs of the other openers stay when a batch falls back
  (duplicates once they really open).
- Challenge expiry rarely happens naturally in short debates (leftovers
  expire at finish).
- Diagnostics reason codes are English machine reasons.
- Retrieval-cache hit rate in ordinary turns is low.
- Trace kinds `moderator_command` / `topic_changed` are declared but
  never written.
- The circular pair cap is often pre-empted by the repeated-challenge
  drop.
- Simulation debates use lexical repetition signals only.
- A resumed round counts hybrid-coordinator calls from zero.
- Verification prompts do not share passages across claims (T8, not
  done).
- Real-model summary quality is unmeasured (FakeLLM only).
- FakeLLM output is seeded by the whole prompt, which carries random
  intervention ids: unscripted fake debates are not reproducible turn
  by turn (tests that assert content must script the turns).

### Commits (`git log main..HEAD --oneline`)

```text
49e5432 test(e2e): script every turn of the phase 5 scenario
17a9444 docs: record phase 5 close evidence
6cd5a54 test(e2e): cover phase 5 dynamics end to end with FakeLLM
a79e157 docs(odd): record phase 5 T9 evidence
f233b05 feat(frontend): show direct challenges, pending replies, repetition badges and moderator diagnostics
f91a62a feat(api): add debate diagnostics endpoint and repetition flags on interventions
85c468e docs(odd): record phase 5 T8 evidence
42ee338 perf(verification): cache claim extraction and add verification and usage diagnostics
14aee47 perf(knowledge): cache retrieval per debate and log RAG diagnostics
ae15485 docs(odd): record phase 5 T7 evidence
58b03b8 feat(orchestration): detect repetition and circular exchanges
b39c3cd fix(coordinator): drop party_reaction as a standalone ambiguity signal
71dee11 docs(odd): record phase 5 T6 evidence
591b582 feat(orchestration): stream round-1 openings in parallel
2c34ea0 docs(odd): record phase 5 T5 evidence
5fad0c3 feat(memory): add incremental structured summaries of older turns
7d1da21 docs(odd): record phase 5 T4 evidence
1675569 feat(coordinator): break real balance ties with a hybrid LLM coordinator
83fa246 fix(challenges): expire pending challenges when the debate finishes
23eeef9 docs(odd): record phase 5 T3 evidence
b9f6ec8 feat(debate): add direct challenges and reply requests
18feae8 docs(odd): record phase 5 T2 evidence
1cc4f29 feat(observability): add llm call diagnostics and role models
029ba7d docs(odd): record phase 5 T1 evidence
9094cda feat(observability): add structured json logging and debate trace
```

The `49e5432` commit also carries this document's update. Branch diff before T10: 127 files, +17444 / −468.
`chore(release): close phase 4` (`2736fc2`) was the user's merge commit
into `main`; its Phase 5 counterpart is the user's merge, so no marker
commit is created here.

### Pending Phase 6 work

Not started. Its scope is not defined in the repository; it requires
explicit authorization.

## Manual `.env.example` additions

All 21 `AGORA_*` settings added in Phase 5, checked against
`src/agora/config.py` (`git diff main..HEAD`); defaults shown (the
commented ones are unset by default). `.env.example` is user-owned:
append manually.

```dotenv
# Structured logs (JSON lines, rotated). Default dir: <AGORA_DATA_DIR>/logs
# AGORA_LOG_DIR=data/logs
AGORA_LOG_MAX_BYTES=10485760
AGORA_LOG_BACKUP_COUNT=5
AGORA_LOG_JSON_CONSOLE=false
# true logs redacted previews of prompts/passages (length + hash otherwise)
AGORA_LOG_CONTENT=false
AGORA_LOG_QUEUE_SIZE=10000
# Models of the system roles; unset uses each debate's model
# AGORA_COORDINATOR_MODEL=gemini/gemini-flash-lite-latest
# AGORA_SUMMARY_MODEL=gemini/gemini-flash-lite-latest
# Direct challenges: rounds before a pending challenge expires, and
# consecutive challenge answers between two parties before deferring
AGORA_CHALLENGE_EXPIRY_ROUNDS=2
AGORA_MAX_PAIR_EXCHANGES=2
# Hybrid coordinator: the coordinator model may break real balance ties
# only; any failure keeps the deterministic choice
AGORA_HYBRID_COORDINATION_ENABLED=true
AGORA_COORDINATOR_TIMEOUT_SECONDS=8
AGORA_COORDINATOR_MAX_CALLS_PER_ROUND=2
# Hybrid memory: summarize once this many older turns accumulated; the
# summary's prompt size limit (also the fallback excerpts budget)
AGORA_MEMORY_SUMMARY_BATCH=4
AGORA_MEMORY_SUMMARY_MAX_CHARS=2000
AGORA_MEMORY_SUMMARY_TIMEOUT_SECONDS=20
# Parallel openings: opening statements streaming at once (1-16)
AGORA_MAX_PARALLEL_LLM_CALLS=3
# Repetition detection (no LLM call): local embedding cosine and word
# 3-gram Jaccard thresholds (cosine calibrated for multilingual-e5-small)
AGORA_REPETITION_DETECTION_ENABLED=true
AGORA_REPETITION_SIMILARITY_THRESHOLD=0.94
AGORA_REPETITION_NGRAM_THRESHOLD=0.5
# Claim extractor of the fact-checker; unset uses the fact-check model
# AGORA_CLAIM_EXTRACTION_MODEL=gemini/gemini-flash-lite-latest
```
