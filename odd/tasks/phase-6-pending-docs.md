# Phase 6 — docs snippets waiting for docs/architecture.md

Insert at T13 (or when the owning writer is free), then delete this file.

## From T4 (analytics, commit 5de1f77)

### Usage and cost analytics

Read-only, computed on each request from persisted records
(`agora.analytics`, adapter `persistence/sqlite/analytics_repository.py`).
No LLM call, no write.

- `GET /api/analytics`: spend, tokens and calls over every debate;
  cost by provider/model and by role (call `purpose`); average cost and
  duration over completed debates (`stopped`, legacy `finished`).
- `GET /api/debates/{id}/analytics`: cost by party, role and round;
  accounting; latency; retrieval, verification-cache and coordination
  metrics.

Semantics:
- One ledger row per LLM call, updated in place from `pending`, so sums
  never double count. Budget holds live only in `BudgetGuard` memory and
  are never added. A retry is a new call; a cache hit has no row.
- `reported_*` = rows whose usage the provider reported (`actual`),
  priced with Agora's price table; `null` when none reported.
  `estimated_*` = `estimated`, `incomplete` and `pending` rows (worst
  case or conservative estimate). Missing usage is counted in
  `calls_without_reported_usage`, never invented.
- `failed_or_cancelled_calls` = `incomplete` rows; the ledger does not
  split failed from cancelled.
- Duration = first round start to last round end; `null` while any
  round is open or when there are no rounds. Never stored (D4).
- Retrieval latency, passages and empty queries come from
  `retrieval_logs`. Cache rates, verdicts and speaker selections come
  from the fail-safe trace (lost events are not counted). Rates are
  `null` without a denominator.
- Verification cache hit rate = cached verdicts / `claims_verified`.
- `unavailable[]` lists metrics with no persisted source:
  `provider_billed_cost`, `failed_vs_cancelled_split`.

## From T5 (observability)

### Diagnostic export
`GET /api/debates/{id}/diagnostics/export` downloads `<title>-diagnostics.json`
(`schema_version: 1`) for any status, read-only, with no LLM call. It lists rounds,
every trace event with its component and correlation ids, moderator commands, the
LLM ledger and search requests, analytics, retrieval logs and errors. Credentials,
prompts, document/transcript/topic text and model reasoning are excluded.

### Trace events
`moderator_command`: one per settled command (outcome, code, ids); a replayed id
adds none. `topic_changed`: bounded topic, intervention id, dropped challenges.
Both are written in the background, in order per debate, and never delay an ack.
Known limitations: remove "Trace kinds not written"; failed retrievals no longer
count as cache lookups; sequence gaps are harmless (order and dedupe use
`UNIQUE(debate_id, sequence)`); FakeLLM text varies only with concurrent call
order (tests assert structure); summary quality needs authorized real-model runs.
