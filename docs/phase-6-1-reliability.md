# Phase 6.1 — Debate reliability: challenges, calls and citations

This document covers brief §10 (citations), §11 (challenge lifecycle) and
§12 (failed and cancelled LLM calls). The evidence debate is
`134282dcd9514b1da55fb7f9d6f49f13` (stopped by the moderator).

## Challenge lifecycle (§11)

### Observation 1: a challenge stayed `pending` after the stop

**Not valid; fixed.** The terminal status change expired pending
challenges only for `finished` (`expire_on_finish`). A moderator stop
writes `stopped`, so challenge 66 stayed `pending` in a debate that can
never run again: a terminal debate held an actionable challenge.

Now every terminal status (`stopped`, `finished`, `failed`) expires the
pending challenges **in the same transaction as the status write**
(`SqliteDebateRepository.update_status` → `expire_on_terminal`), with
the reason preserved:

| Debate status | Challenge status | `reason`          |
|---------------|------------------|-------------------|
| `stopped`     | `expired`        | `debate_stopped`  |
| `finished`    | `expired`        | `debate_finished` |
| `failed`      | `expired`        | `debate_failed`   |

`resolved_round` is the debate's last round; `resolved_by_intervention_id`
stays `NULL`. Pausing, resuming, `interrupted` and crash recovery never
close challenges (those debates can continue). All terminal writes go
through `update_status`; recovery only writes `paused`, `interrupted` or
`awaiting_verification`.

**Idempotence.** Every transition only updates `status = 'pending'` rows,
and the lifecycle table refuses any write out of a terminal status, so a
retried stop, a second stop or a recovery never changes an answered,
expired or dropped challenge.

### Observation 2: one intervention answered two challenges

**Valid by design.** Challenges 63 and 65 were both raised by PP against
Democracia 21. Resolution (`orchestration/challenges.py`, `resolution`)
answers, with the target's next turn, every pending entry of the oldest
source it owes plus the sources the turn mentions. D21's reply answered
both PP challenges because both came from the same source. Each challenge
row records the same `resolved_by_intervention_id`, which is the correct
association.

A turn never answers a challenge from a source it neither owes first nor
mentions, and never answers challenges addressed to another party
(regression tests in `tests/orchestration/test_challenges.py`).

### Historical debates

Migration 30 closes, once, the challenges older versions left `pending`
in `stopped`, `finished` or `failed` debates, with the same reasons as
above (`resolved_at` = migration time). Only `pending` rows of terminal
debates change; answered, expired and dropped rows and live debates are
untouched. This was chosen over read-side filtering because every reader
(coordinator, REST, exports, analytics, frontend chips) then sees one
consistent state.

## Call end reasons (§12)

### Investigation of the evidence debate

The two extra spokesperson calls were the gap early cut: the speaker
wrote a "no consta" phrase, the stream was closed early, a web search
ran and the turn was retried with web sources
(`intervention.cancelled`, reason `web_search_retry`). They were logged
`llm.call.cancelled reason=closed_early` with cost `incomplete`. Expected
behavior, not provider errors; the ledger just did not store why.

### Semantics

`cost_records.end_reason` (migration 30) stores why each call ended
(`agora.billing.models.CallEndReason`); `CostRecord.outcome` is its coarse
class:

| Outcome     | End reasons |
|-------------|-------------|
| `completed` | `completed` |
| `cancelled` (expected, never an error) | `cancelled_web_search_retry`, `cancelled_word_limit`, `cancelled_closed_early`, `cancelled_moderator_pause`, `cancelled_moderator_stop`, `cancelled_moderator_message` (superseded by a moderator message), `cancelled_moderator_ended`, `cancelled_server_shutdown`, `cancelled` |
| `failed`    | `failed_provider`, `failed_timeout`, `failed_invalid_output` (stream ended without a completed response), `failed_error`, `interrupted` (server crash, set by startup recovery) |
| `unknown`   | `incomplete` rows stored before migration 30 |
| `pending`   | call still open |

How the reason reaches the row (`agora.billing.metered`):

- A consumer closing a stream on purpose wraps the close in
  `call_end_reason('cancelled_web_search_retry')` (a context variable read
  by the metered stream's cleanup). Without it an early close is
  `cancelled_closed_early`.
- The runner calls `note_cancellation(debate_id, run.stop_reason)` right
  before cancelling a debate task (pause, stop, moderator message, end of
  round, shutdown) and `forget_cancellation` when the run ends.
- A budget refusal never reaches the provider and writes no row; it is
  logged as `llm.call.refused` (`end_reason=budget_refused`).

Token accounting is unchanged: a cancelled or failed call still records
the prompt tokens plus the output tokens received so far
(`accounting_status = 'incomplete'`).

### Diagnostics and analytics

- Diagnostic export (schema version 2): every call has `end_reason` and
  `outcome`. `errors.failed_llm_calls` / `errors.failed_search_requests`
  list only `failed` and `unknown` rows (version 1 listed every
  `incomplete` row as `failed_or_cancelled_*`). Cancellations are listed
  under `call_outcomes.{llm_calls,search_requests}.cancelled`, with
  `by_end_reason` counts.
- Analytics `usage` keeps `failed_or_cancelled_calls` and adds
  `failed_calls`, `cancelled_calls` and `end_reasons`.

## Citation mapping (§10)

- `intervention_citations.marker` (migration 30) stores the `F<n>` marker
  the turn used for each local citation (`Citation.marker`); external
  citations already stored `W<n>`. The spoken `content` is unchanged:
  markers stay in storage for traceability; presentation is a rendering
  concern.
- REST and live events expose `marker` as stored (`null` for historical
  rows).
- Historical rows: the marker is inferred deterministically as the
  citation validation assigned it — the distinct valid `[Fn]` markers of
  the content in first-appearance order, skipping the turn's
  `invalid_citation_markers` (`api.schemas.citation_markers`; mirrored in
  the frontend `inferCitationMarkers`).
- JSON export: each timeline citation has `marker` and `marker_inferred`;
  external citations keep their per-turn `marker`. `external_sources` is
  one entry per source and has no marker (markers are per intervention).
- Markdown export: `- [F2] pp.pdf, p. 35 — «excerpt»`; inferred markers
  are noted `(marcador deducido del orden de aparición)`, and a citation
  the text does not mark is labelled `#<position>` and noted.
- Frontend: `[Fn]` / `[Wn]` (also grouped, `[F1, W2]`) render as small
  superscript links to the cited passage (filename, page, excerpt in the
  tooltip) or external source (publisher, kind). A marker the turn did
  not cite stays visible as plain text. `[hipotético]` and
  `[sin verificar]` render as discreet badges with a tooltip.

## Migration 30

```sql
ALTER TABLE cost_records ADD COLUMN end_reason TEXT;
ALTER TABLE intervention_citations ADD COLUMN marker TEXT;
UPDATE challenges ... -- pending challenges of terminal debates expire
```

Additive nullable columns; historical rows keep `NULL`. Tested on a fresh
database and on a v29 database with data.
