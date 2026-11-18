# Phase 3.1 — Verification reliability and source versioning

## Objective

Make Phase 3 fact-checking reliable before Phase 4: failed verifications
pause progression and are recoverable by the moderator, contradictions
persist across rounds until explicitly corrected, and documents carry
explicit publication dates and versions used conservatively by the
verifier. Phase 4 is out of scope.

## Problem / root causes

1. **Failures**: `fact_check` node (graph.py:369-387) always begins the
   next round; `failed` is in `_SETTLED` (fact_check.py:63-70) so it can
   never be retried; the runner has no resume path (`_prepare` only
   accepts `created`; `initialize` hard-codes round 1 and
   `next_sequence=1`).
2. **Feedback**: `DebateContext.round_feedback(n - 1)` reads only the
   immediately previous completed round (graph.py:157-167, 245-246); no
   resolution tracking exists on claims.
3. **Documents**: `Document` has only ingestion timestamps and
   `content_hash`; no publication date / version; verifier passages show
   no temporal context; cache fingerprint ignores metadata.

## Scope (authorized: Phase 3.1 only)

Failure pause + retry/continue (minimal moderator controls only),
persistent bounded feedback with explicit correction tracking, document
temporal/version metadata (ingest, edit, retrieval, verification),
frontend, migrations, tests, docs. No general pause/resume, topic change
or mid-round intervention (Phase 4).

## Constraints

- Preserve architecture, REST/WS envelopes, Phase 3 behavior otherwise.
- Schema only via new migrations (latest 8 → 9, 10…).
- All LLM calls via `MeteredLLMClient`; `web_search_enabled = False`.
- No paid LLM calls. Never modify `references/`. Python: 2 spaces,
  single quotes, typed, ≤80 cols. Run pytest on `tests/` (never repo
  root: it collects `references/`).
- Branch `feat/phase-3-1-verification-reliability` stacked on
  `feat/phase-3-fact-checking` (18f480a, not merged). Delivery
  `single-pr`. RDD off (global).
- The uncommitted `.env.example` change belongs to the user; never stage it.

## Design decisions

### Failure handling (T1)

- New `DebateStatus.awaiting_verification`: progression is paused at a
  round boundary because that round's verification failed. The runner
  task ends (no held connection); startup recovery only touches
  `running`, so the decision survives restarts.
- The `fact_check` node no longer begins the next round when the round's
  verification ends `failed`; it raises a typed signal handled by the
  runner (debate → `awaiting_verification`, reason
  `verification_failed`, `error` event with the round). Applies to the
  final round too (never `finished` silently).
- Budget refusal during verification also → `awaiting_verification`
  (round `paused`, error `budget`) instead of a dead-end `paused`.
- Verifier timeout: `AGORA_FACT_CHECK_TIMEOUT_SECONDS` (asyncio level)
  → round `failed` with error `timeout`.
- Moderator actions (WebSocket, like start/stop): `retry_verification`
  and `skip_verification`, only valid in `awaiting_verification`.
  - Retry: re-runs the round verification on persisted interventions
    (no regeneration), metered + budget seeded from the ledger; attempt
    counter increments; success → debate continues from round N+1 (or
    finishes); failure → stays awaiting with the new reason.
  - Skip: round verification `skipped` (new status, "continued without
    verification"), then continue / finish. Never shown as verified.
- Continuation: graph state gains optional `start_round`; `initialize`
  opens that round and the runner seeds `next_sequence = max + 1` (keeps
  recovery's checkpoint check valid). Old checkpoints lack the key →
  default 1.
- Attempts: `round_verifications.attempt` + `verification_attempts`
  history table (one row per attempt: status, error, cost, timestamps).
  Claims are replaced atomically on success (no duplicates). Cost per
  attempt and round total are explainable from the ledger.
- As implemented (T1):
  - Signal `VerificationAwaitingDecision` (orchestration.fact_check);
    runner `_settle` → `awaiting_verification`, reason
    `verification_failed`, `error` event `{code, message, round_number,
    error}`. Budget refusal: round `paused`, error `budget`.
  - Timeout `AGORA_FACT_CHECK_TIMEOUT_SECONDS` (default 120) via
    `asyncio.wait_for`; the metered client settles the cut-off call as
    `incomplete`.
  - Attempt row written `pending` before any call and settled after;
    attempt cost = round ledger total after − before (crash-cut attempts
    keep `cost_eur` NULL). Pre-migration rounds: `attempt` 1, no history.
  - Continuation replays persisted interventions into the coordinator
    (last speaker / turn history) before opening `start_round`;
    `next_sequence` = max stored + 1; recursion limit over the remaining
    rounds.
  - Recovery rule: a `running` debate with no `running` round whose
    highest round is `completed` and whose verification for it is
    `pending`/`failed`/`paused` → `awaiting_verification`
    (`verification_failed`), pending verification/attempt → `failed`
    `interrupted`. Covers crashes during the first attempt and retries.
    Crash after a completed verification but before the next round opens
    → still `interrupted`.
  - WS: `retry_verification` / `skip_verification`; error code
    `not_awaiting_verification`. Debate `running` during a retry.

### Persistent feedback (T2)

- Claims gain `resolution` (`open | acknowledged | corrected`),
  `resolved_by_intervention_id`, `resolved_at`; tracked for
  `contradicted` findings only. `insufficient_evidence` is never a
  contradiction.
- Stable short reference per claim (`V-xxxxxx`, derived from the claim
  id) shown in prompts and UI.
- Explicit, deterministic correction: an intervention by the responsible
  speaker containing `[RECTIFICO V-xxxxxx]` → `corrected`;
  `[RECONOZCO V-xxxxxx]` → `acknowledged`. Parsed after the intervention
  is persisted; interventions are never edited. Silence never resolves.
- Bounded selection across all completed rounds (cap items + chars),
  priority: own unresolved contradictions → topic-relevant (overlap with
  question / recent turns) → others' contradictions → recent findings.
  Dedupe by claim id.
- As implemented (T2):
  - `VerifiedClaim` gains `ref`, `resolution`, `resolved_by_intervention_id`,
    `resolved_at`. Migration 10 adds the three claim columns (default
    `open`). `ref` = `V-` + first 6 hex of the `clm-` hash (sha256 of the
    id otherwise); assigned per debate in storage order, a later colliding
    claim gets a longer prefix, so assigned refs never change.
  - Repository: `list_feedback_candidates(debate_id, before_round)`
    (contradicted + insufficient of `completed` rounds only) and
    `resolve_claim` (contradicted only, forward-only, idempotent → `None`
    when unchanged). `save_round` keeps a still-contradicted claim's
    resolution; retries only save non-completed rounds (no claims yet).
  - `orchestration.corrections`: markers parsed after
    `intervention.completed`; strongest marker per ref wins; others
    ignored + logged. Event `claim.resolved` `{claim_id, ref,
    round_number, speaker_id, resolution, resolved_by_intervention_id,
    resolved_at}` with the intervention id.
  - Findings (REST + `round.verified`) gain `ref`, `round_number`,
    `resolution`, `resolved_by_intervention_id`, `resolved_at`. Pending
    contradictions are derived by the frontend: `status ==
    'contradicted'` and `resolution != 'corrected'` (no separate list).
  - `orchestration.feedback.select_feedback`: max 8 items, section capped
    at 2400 chars; dedupe by id and normalized text; topic overlap =
    accent/case-folded words ≥4 chars minus stopwords of the question and
    the last 3 interventions. Acknowledged own claims stay visible after
    open ones, labelled «Contradicha, reconocida sin rectificar».
    Insufficient lines: «Evidencia insuficiente: no confirma ni refuta»,
    own only, last 2 rounds. Quotes defuse `[RECTIFICO…]`/`[V-…]`.
  - Fake responder: `[RECTIFICO V-…]` per open own contradicted line.

### Document metadata (T3)

- `documents` gain `publication_date`, `effective_date` (ISO date,
  optional), `document_version`, `source_title` (optional),
  `metadata_updated_at`. Unknown stays NULL (never invented).
- Upload accepts the fields; `PATCH /api/documents/{id}/metadata` edits
  them only (not filename/party → ids preserved). No re-embedding and no
  Qdrant writes: temporal metadata is joined from SQLite by `document_id`
  where passages are rendered.
- Reindex / unchanged upload preserves stored metadata.
- Versions: documents sharing `source_title` (casefold) and party are
  versions of one source; exposed in the API; never ordered by upload
  time.
- Verifier: passages show date/version/effective date ("desconocida");
  Spanish temporal rules; deterministic flags `temporal_conflict`
  (evidence from several versions of a source disagreeing → conservative
  verdict, high uncertainty) and `undated_source` (raises uncertainty).
  Dates alone never imply a position change. Cache fingerprints include
  temporal metadata; `PROMPT_VERSION` bumped.
- As implemented (T3):
  - Migration 11: the five `documents` columns, `claims.flags` and
    `verification_cache.flags` (`'[]'`), `claim_evidence.publication_date`
    / `document_version` (NULL for historical rows).
  - Validation in `knowledge.models` (`parse_iso_date`: strict
    `YYYY-MM-DD`, real dates; labels: printable, whitespace collapsed,
    version ≤60, title ≤200, blank → None); `knowledge.metadata` holds
    `parse_metadata` (Spanish `MetadataFieldError`), `source_versions`
    and ordering (dated oldest first, undated last, then version, id).
  - Repository `save` never writes metadata columns of an existing row;
    only `update_metadata` does (sets `metadata_updated_at`). Ingestion
    re-reads the row after processing; an unchanged upload with new
    metadata is a metadata edit. `KnowledgeRuntime.update_metadata`
    writes through the locked repo without building the stack (no
    embedder, no Qdrant).
  - Upload form: blank/omitted metadata keeps stored values (clearing is
    PATCH-only with explicit null). 422 `loc ['body', field]`.
  - `version_ambiguity`: siblings exist and some member is undated, or
    two share a date with different labels.
  - Verifier: `SourceContext` per passage (from `DocumentLookup.get` +
    `list_documents`); flags recomputed in `_settle` on every reuse
    (cached verdicts reflect the current corpus). `temporal_conflict` =
    supports and contradicts from different documents of the same source
    key + party, or same party with different known dates; undated
    conflicts stay plain conflicts (no flag). Debate (speaker) passage
    header unchanged (optional item skipped).
  - T3b: `verification_repository.py` persists `claims.flags` (JSON
    array), evidence `publication_date`/`document_version` snapshots and
    `verification_cache.flags`; pre-migration-11 rows read `[]`/null.
    Snapshots never change after a later PATCH.

### Frontend (T4, as implemented)

- Decision controls live in the awaiting round's `RoundVerificationPanel`
  (latest `failed`/`paused` verification while the debate is
  `awaiting_verification`): reason, «Intento actual», attempts history
  (status, reason, cost or «coste desconocido»), «Reintentar
  verificación» and «Continuar sin verificar» (inline confirmation). The
  reducer keeps `decisionPending` until a status change, an error or a
  snapshot (no double submit); decisions are never queued while
  disconnected (`decision_not_sent` connection alert). The
  `verification_failed` error event is not an alert: the status bar
  explains the state. `skipped` reads «Continuada sin verificación».
- «Contradicciones pendientes» (collapsible, above the interventions,
  only when the debate has verifications) is derived by
  `contradictionViews`: `contradicted` findings of `completed` rounds;
  `corrected` ones under «Ver rectificadas». No counts per party.
  `claim.resolved` updates the finding by claim id (idempotent). Markers
  become chips («Rectificación V-…», raw marker in `title`) linking to
  `#finding-<claim_id>` when the ref is known.
- Documents: «Publicación» (or a distinct «Fecha desconocida»),
  vigencia, versión, fuente; «Versiones de esta fuente: …» merges the
  document into its siblings with the backend order and states that the
  order does not say which is right; ambiguity warning. Upload sends
  only non-blank metadata; «Editar fechas y versión» opens an inline
  form that PATCHes only changed fields (emptied → `null`) and shows 422
  messages per field (`ApiError.fieldErrors`). The list is reloaded
  after an upload/edit that involves sibling versions.

## Tasks

- [x] **T1 Failure pause, retry, continue** — backend + tests. Route:
  delegated (one writer; 2+ non-trivial files). Commits `d87af3c`
  (orchestration, persistence, REST DTO) and `99c2597` (WebSocket
  controls).
- [x] **T2 Persistent feedback + corrections** — backend + tests. Route:
  delegated (one writer; 2+ non-trivial files). Commit `25f782d`.
- [x] **T3 Document dates/versions** — backend + tests. Route: delegated
  (one writer; 2+ non-trivial files). Commits `888b366` (knowledge,
  migration 11, REST), `0becd4f` (verification) and `75ff881` (T3b:
  persisted flags and evidence snapshots).
- [x] **T4 Frontend** — failure controls, pending contradictions view,
  document metadata. Route: delegated (one writer; 2+ non-trivial
  files). Commits `950f8e1` (failed verification decisions), `76e119a`
  (pending contradictions, refs/resolutions, flags, evidence dates,
  markers) and `dbd4467` (document dates/versions, edit form).
- [x] **T5 Docs + close**. Route: delegated (large doc read; one
  writer, docs only). Commit `9c2d80e` (`docs/architecture.md`) plus
  the close-evidence commit of this document.

## Checks

Backend: `poetry run pytest -q tests`, `poetry run ruff check .`,
`poetry run ruff format --check .`, `poetry run mypy`.
Frontend (`frontend/`): `npm test`, `npm run typecheck`, `npm run lint`,
`npm run build`.

## Progress

- Branch created; exploration done; baseline 556 backend / 186 frontend.
- T1 done: 574 passed, 2 skipped; ruff check/format and mypy clean. New
  tests were written after the implementation (RED observed only on the
  four Phase 3 tests whose expected behavior changed). Docs
  (`docs/architecture.md`) pending for T5.
- T2 done: 592 passed, 2 skipped; ruff check/format and mypy clean. New
  tests were written alongside/after the implementation (no RED run
  observed for them); the Phase 3 tests whose expected prompt format
  changed failed first and were updated. Single commit (graph.py mixes
  both halves; no interactive staging). Docs pending for T5.

- T3 (partial): 625 passed, 2 skipped; ruff check/format and mypy clean;
  commit `888b366` also verified alone in a temporary worktree (615
  passed). New tests written after the implementation; RED evidence by
  mutation: letting `save` overwrite metadata fails the reupload/reindex
  test; disabling the temporal rule or the metadata fingerprint fails 3
  temporal tests.

- T3b done: 629 passed, 2 skipped; ruff check/format and mypy clean.
  Mutation check: writing `'[]'` for flags fails 3 tests (REST, repo,
  stored-verdict snapshot).

- T4 done: frontend 231 tests passed (186 → 231); `npm run typecheck`,
  `npm run lint` (0 warnings) and `npm run build` clean. Tests written
  right after each unit's implementation (no RED run before code);
  mutation check: re-enabling the `verification_failed` alert fails the
  awaiting-flow test. Docs (`docs/architecture.md` frontend section)
  pending for T5.

- T5 done: `docs/architecture.md` updated for Phase 3.1 (statuses,
  orchestration outcomes, verification decisions, recovery, migrations
  9–11 and historical reads, REST/WS additions, timeout setting,
  attempts and cost, cumulative feedback and markers, temporal rules and
  flags, cache key, document metadata/versions, frontend, limitations,
  Phase 4 deferred); internal anchors checked. Full checks re-run on
  `1fe6364` (source unchanged by T5) — see the evidence table.


## Verification evidence (T5, full checks)

| Command | Observed result |
|---------|-----------------|
| `poetry run pytest -q tests` | 629 passed, 2 skipped (31.1 s) |
| `poetry run ruff check .` | All checks passed |
| `poetry run ruff format --check .` | 193 files already formatted |
| `poetry run mypy` | Success: no issues found in 183 source files |
| `npm test` (`frontend/`) | 13 files, 231 tests passed |
| `npm run typecheck` | `tsc -b` clean (exit 0) |
| `npm run lint` | `oxlint` clean (exit 0) |
| `npm run build` | Built (JS 270.29 kB, CSS 9.20 kB) |

No check failed, was skipped or is pending. Baseline before Phase 3.1:
556 backend / 186 frontend tests.

## Definition of done

| # | Brief item | Evidence |
|---|------------|----------|
| 1 | Failures pause safely | `test_verifier_failure_pauses_the_debate_before_the_next_round`, `test_invalid_verifier_output_awaits_a_decision`, `test_a_source_policy_refusal_awaits_a_decision`, `test_budget_refusal_during_verification_awaits_a_decision`, `test_verifier_timeout_fails_the_round`, `test_a_failed_final_round_waits_then_finishes`, `test_an_awaiting_debate_survives_a_restart`, `test_a_crash_during_a_retry_keeps_the_debate_awaiting` — `d87af3c` |
| 2 | Retry / bypass | `test_retry_after_failure_continues_and_completes`, `test_skip_continues_without_verification`, `test_decisions_require_an_awaiting_debate`, `test_a_running_retry_rejects_another_decision`; WS `tests/api/test_verification_decisions.py` (5 tests); UI `950f8e1` — `d87af3c`, `99c2597` |
| 3 | Retries without duplicates | `test_repeated_retries_keep_history_without_duplicates`, `test_attempts_are_stored_once_per_attempt` — `d87af3c` |
| 4 | Unresolved contradictions across rounds | `test_an_uncorrected_contradiction_stays_in_later_prompts`, `test_feedback_survives_a_restart_through_a_retry`, `test_feedback_candidates_come_only_from_completed_rounds`; UI pending view `76e119a` — `25f782d` |
| 5 | Explicit corrections resolve | `test_an_explicit_rectification_resolves_the_claim`, `test_an_acknowledgement_keeps_the_claim_visible`, `test_markers_for_others_or_unknown_claims_are_ignored`, `test_insufficient_evidence_is_never_a_resolvable_contradiction`, `test_resolutions_only_move_forward`, `tests/orchestration/test_corrections.py` — `25f782d` |
| 6 | Feedback bounded | `test_feedback_is_capped_in_characters_across_many_rounds`, `test_feedback_dedupes_and_excludes_corrected_claims`, `test_feedback_lists_own_contradictions_then_others_then_insufficient`, `test_topic_relevant_contradictions_come_before_other_ones` — `25f782d` |
| 7 | Documents support dates / versions | `tests/api/test_document_metadata.py` (upload, PATCH, validation, versions ordering, no re-embedding, no stack build); UI `dbd4467` — `888b366` |
| 8 | Historical citations valid | `test_historical_citations_survive_metadata_edits`, `test_metadata_edit_keeps_ids_chunks_and_never_reembeds`, `test_stored_verdict_keeps_flags_and_snapshot_after_edit`, migrations `test_v9_…`, `test_v10_…`, `test_v11_…` — `888b366`, `75ff881` |
| 9 | Temporal uncertainty conservative | `tests/verification/test_temporal_context.py` (11 tests: older version not contradicting, temporal conflict, undated, multiple versions, cache invalidation, neutralization) — `0becd4f`, `75ff881` |
| 10 | Existing debate functionality operational | Full backend suite (Phase 1–3 tests) 629 passed; frontend 231 passed |
| 11 | All tests pass | Evidence table above |
| 12 | No paid LLM requests | Every test uses `FakeLLM` or scripted fakes; `tests/conftest.py` keeps litellm off its remote price map; default backend `fake`; no real model was called during Phase 3.1; `web_search_enabled = False` |

## Known limitations (Phase 3.1)

Recorded in `docs/architecture.md` → Known limitations:

- Markers rely on agent compliance; correction detection is
  deterministic only (plain-word corrections are not detected, marker
  content is not checked).
- Refs are 6 hex chars; collisions get a longer prefix (refs of
  different lengths).
- Temporal flags are recomputed against the current corpus on cache hits.
- Version grouping only by exact normalized `source_title` + party.
- The debate (speaker) passage header does not show publication date or
  version.
- A budget-refused verification awaits with reason `verification_failed`
  (only message and `error: budget` differ); without budget extension a
  retry is refused again.
- Feedback caps (8 items / 2400 chars) can leave lower-priority findings
  out of a turn.
- No general pause/resume (Phase 4).

## Decisions needing approval

1. New debate status `awaiting_verification` (and round verification
   status `skipped`).
2. WebSocket decision messages `retry_verification` /
   `skip_verification` and error code `not_awaiting_verification`.
3. Marker syntax `[RECTIFICO V-xxxxxx]` / `[RECONOZCO V-xxxxxx]`.
4. Version grouping by `source_title` (normalized) + party.
5. A budget refusal during verification now awaits a moderator decision
   instead of a plain `paused`.

## Phase 3.1 commits

`3430fe6`, `d87af3c`, `99c2597`, `2141f0a`, `25f782d`, `aa42d49`,
`888b366`, `0becd4f`, `b837fa7`, `75ff881`, `917065c`, `950f8e1`,
`76e119a`, `dbd4467`, `1fe6364`, `9c2d80e`, plus the close-evidence
commit of this document.

## Next step

Phase 3.1 is complete. Phase 4 requires explicit authorization. Push,
PR and merge remain the user's decisions.
