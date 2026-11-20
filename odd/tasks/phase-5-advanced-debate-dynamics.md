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
- [ ] **T2 LLM diagnostics + role models** — `llm_call_id`, model,
  provider, tokens, estimated/actual cost, latency, timeouts,
  cancellations, retries, cache hits logged from the metered client;
  `AGORA_COORDINATOR_MODEL` / `AGORA_SUMMARY_MODEL` resolution; new
  purposes `coordination` and `summary`. Route: delegated.
- [ ] **T3 Direct challenges and reply requests** — structured mention
  intents (challenge, clarification, question, reply request) linked to
  target intervention ids; target validation; persisted challenges with
  resolution state across rounds and pause/resume; deterministic
  coordinator rules with anti-loop and anti-monopolization; repeated
  requests never grant extra turns. Route: delegated.
- [ ] **T4 Hybrid coordinator LLM fallback** — ambiguity detector,
  structured response validated against eligible ids, timeout and
  deterministic fallback, metered calls, persisted operational
  decisions with explainable reasons, coordinator diagnostics.
  Route: delegated.
- [ ] **T5 Hybrid memory summaries** — incremental structured summary of
  interventions older than the recent window, epistemic categories,
  intervention references, validation (no invented ids/citations),
  malformed-summary fallback, bounded size, versions persisted, restart
  recovery, memory diagnostics. Route: delegated.
- [ ] **T6 Parallel openings** — concurrency limit, aggregate budget
  reservation, shared context snapshot, multiple live interventions with
  isolated streams, deterministic persistence order under a lock,
  cancellation / partial failure / pause-stop. Route: delegated.
- [ ] **T7 Repetition and circularity detection** — deterministic
  n-gram + local embedding similarity, configurable thresholds,
  clarification / new-evidence exemptions, circular exchange and
  repeated-challenge detection, coordinator redirection, warnings and
  logged reasons; never alters published text. Route: delegated.
- [ ] **T8 Token optimization + RAG/verification/memory diagnostics** —
  retrieval cache, avoid re-verifying unchanged claims, bounded
  contexts, token/cost statistics; RAG and verification diagnostics.
  Route: delegated.
- [ ] **T9 Frontend** — challenge targets, pending replies, repetition /
  unresolved warnings, lightweight moderator diagnostics view (tokens,
  cost by participant and system agent, coordinator decisions,
  warnings) + backing endpoint. Route: delegated.
- [ ] **T10 E2E FakeLLM scenarios, regression, docs, close** — full
  backend + frontend suites, architecture.md, final report.
  Route: delegated.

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
SQLite, logging, frontend). T1 done (`9094cda`). Next: T2.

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

## Manual `.env.example` additions

```dotenv
# Structured logs (JSON lines, rotated). Default dir: <AGORA_DATA_DIR>/logs
# AGORA_LOG_DIR=data/logs
AGORA_LOG_MAX_BYTES=10485760
AGORA_LOG_BACKUP_COUNT=5
AGORA_LOG_JSON_CONSOLE=false
# true logs redacted previews of prompts/passages (length + hash otherwise)
AGORA_LOG_CONTENT=false
AGORA_LOG_QUEUE_SIZE=10000
```
