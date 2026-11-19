# Phase 4.1 — Moderation reliability and data consistency

## Objective

Stabilize Phase 4 before Phase 5: atomic persistence (intervention +
corrections, moderator command + idempotency record), a terminal
lifecycle for directed moderator questions, a structured correction
protocol that does not depend on fixed Spanish wording, and
`AGORA_MAX_BUDGET_EUR` in `.env.example`. No Phase 5, no unrelated
features, same architecture and stack.

## Problem / current state (exploration, 7ebc3ec)

1. Every SQLite repository commits internally; no caller-owned
   transaction. `graph.speak` (graph.py:464-470) commits the
   intervention (debate_repository.py:151-204), publishes it, writes
   `event_seq`, then applies each correction in its own commit
   (corrections.py:183-231, verification_repository.py:237-271). A crash
   in between leaves an intervention without its corrections.
2. `ModeratorCommandService._handle` (commands.py:116-245) applies the
   effect first (runner connections) and records `moderator_commands`
   afterwards on its own connection (:176). A crash in between applies a
   command without its dedupe record. `status` CHECK only allows
   `accepted|rejected` (migration 12): `pending` needs a table rebuild.
3. Directed questions are derived from the transcript
   (`moderation.pending_directive`); after the target's last possible
   turn they stay unanswered silently; one party turn clears every
   message addressed to that party. Caps live in the coordinator /
   checkpoint, not in the DB (`_replay` rebuilds them).
4. Corrections need an inline marker `[RECTIFICO|RECONOZCO V-…]` plus a
   fixed Spanish lexicon in the marker's sentence
   (`RECTIFY_WORDING`/`ACKNOWLEDGE_WORDING`); other wordings are ignored.
   `LLMClient.stream` is plain text only (`TextDelta`/`StreamCompleted`,
   llm/ports.py:13-75): no tool calls / JSON mode.
5. `AGORA_MAX_BUDGET_EUR` (config.py:54, `Decimal`, `gt=0`, default 100)
   missing from `.env.example`.

## Scope (authorized: Phase 4.1 only)

The four issues above, migrations, frontend status display for directed
questions, tests (pytest, Vitest, FakeLLM), docs. No Phase 5, no new
dependencies, no unrelated refactors, never modify `references/`.

## Constraints

- Preserve REST/WS envelopes (additive changes only), `command_id` /
  `expected_status` protocol, Phase 3.1/4 decisions, migrations 1–15 and
  LangGraph checkpoints readable.
- Transactions short: never hold a write transaction across an LLM call,
  embedding or network operation. No distributed transaction framework.
- All LLM via `MeteredLLMClient`, `web_search_enabled = False`, no paid
  calls (FakeLLM / scripted fakes only).
- Python 2 spaces, single quotes, typed, ≤80 cols; pytest on `tests/`
  only; UI and prompts Spanish, code/docs English.
- `.env.example` is user-owned and blocked for the agent by permission
  rules: the user edits and commits it (agreed in chat). Never stage it,
  nor `.atl/`.
- Branch `feat/phase-4-1-moderation-reliability` from
  `feat/phase-4-human-moderation` (7ebc3ec). Delivery `single-pr` (as
  every previous phase). RDD off (global).

## Design decisions

### Transactions (T1, T2)

- One small async unit-of-work helper over an aiosqlite connection
  (`BEGIN IMMEDIATE` … commit / rollback on any exception) with clear
  ownership: the caller that opens it commits; repositories gain
  no-commit variants used inside it (existing committing methods kept
  for other callers).
- Intervention persistence: candidates for corrections are read before
  the transaction; then one transaction writes intervention + citations
  + correction rows + resolution moves (+ the directed-question answer
  from T4). Events (`intervention.completed`, `claim.resolved`,
  `correction.recorded`) are published only after commit; `event_seq`
  stays a separate post-publish write (already idempotent).
- Commands: pure-SQLite effects (idle moderator message, topic change,
  `set_budget`, mid-turn message row) write the command record in the
  same transaction as the effect, on the same connection. Effects with
  task cancellation / task launch (start, stop, pause, resume, retry,
  skip) use a **pending-first** record: migration rebuilds
  `moderator_commands` with status `pending`; the record is inserted
  `pending` before the effect and settled after the effect is
  persisted. A duplicate id returns the stored result (a pending one
  after a restart has already been settled by recovery). Startup
  recovery settles every `pending` command deterministically from the
  persisted debate state (accepted when the debate reached the command's
  target state, otherwise rejected `command_interrupted`). Acks only
  after the settling commit.

### Directed questions (T4)

- Table `directed_questions(id, debate_id, moderator_intervention_id,
  target_party, status pending|answered|cancelled|unanswerable,
  response_intervention_id, reason, created_at, resolved_at)`, written
  in the same transaction as the moderator row.
- Accept-time feasibility (rebuilt from the DB like `_replay`): if the
  target has no possible turn left (last round and not eligible / round
  full, or debate at its end) the command is rejected
  (`question_unanswerable`, Spanish message). No limits are raised.
- One party turn answers at most one question: the one that directed
  that turn (oldest-first or the T3 latest-first order, kept), linked in
  the intervention's transaction. A turn never resolves an unrelated
  question.
- Terminal outcomes: answered; `cancelled` when the debate is stopped
  or fails; `unanswerable` when the debate finishes (or a round closes
  with no remaining turn for the target) while it is pending. Pause,
  resume and restart preserve pending rows.
- API: snapshot / REST detail list them; new bus event
  `question.updated`.

### Structured correction protocol (T3)

- LLM output stays plain text (no provider structured output exists in
  the abstraction). Explicit compatible protocol: an optional trailing
  metadata block after the visible text, e.g. a sentinel line followed
  by compact JSON listing `{ref, kind}` (kind `corrected` |
  `acknowledged`). A streaming filter withholds the block (never
  streamed, never persisted in `content`); the block is parsed and
  schema-validated after the stream ends; invalid / truncated / cancelled
  → no corrections, visible text intact.
- Resolution no longer depends on wording: ownership, contradicted
  status, earlier completed round, forward-only, de-duplication kept.
  Natural-language correction stays in the visible text (prompt rule),
  not machine-checked.
- Legacy inline markers: still removed from the stream; in new output
  they no longer resolve anything (logged); historical rows readable
  as-is, frontend keeps hiding their syntax.
- The visible word limit ignores the metadata block. Limitation: a
  generation truncated by `max_tokens` may lose its block (→ no
  correction).

## Tasks

- [x] **T1 Atomic intervention + corrections** — unit-of-work helper,
  no-commit repo variants, one transaction in `graph.speak`, events
  after commit, crash-injection tests. Route: delegated (one writer;
  2+ non-trivial files: persistence, graph, corrections). Commit
  f77250b; verifier PASS.
- [x] **T1b T1 verifier follow-ups** (e684f82) — BEGIN inside `try`, cancelled
  commit vs `intervention.cancelled`, stale-plan and second-correction
  failure tests, busy-timeout note. Route: delegated (one writer).
- [x] **T2 Atomic, durable moderator commands** (15a4268 + T2b 9741e52) — record in the effect's
  transaction; pending-first for task effects; migration (rebuild
  `moderator_commands` with `pending`); recovery settles pending;
  crash / duplicate / concurrency tests. Route: delegated (one writer).
- [x] **T2b T2 verifier correction** (9741e52) — command handling survives caller
  cancellation (own task + shield), in-process pending duplicate
  replays the stored result, effect exceptions settle the row with the
  recovery rule, no `accepted` ack without a durable record. Route:
  delegated (one writer).
- [x] **T3 Structured correction protocol** (8b7f289; verifier PASS) — trailing metadata block,
  stream filter, validation, prompt, fake responder, legacy markers,
  wording gate removed. Route: delegated (one writer).
- [x] **T3b T3 verifier correction** (c2e45a4) — sentinel variants, code fences,
  bare refs removed from visible text, duplicate JSON keys rejected,
  mid-text sentinel logged. Route: delegated (one writer).
- [x] **T4 Directed-question lifecycle (backend)** (a7dbcfc; verifier
  PASS with 2 majors → T4b) — table + migration,
  accept-time feasibility, answered in T1 transaction, terminal states,
  scheduling from the table, API/WS, recovery. Route: delegated (one
  writer).
- [x] **T4b T4 verifier correction** (08c0658) — capacity-aware feasibility
  (pending questions vs remaining slots), re-check inside the write
  transaction under `transcript_lock`, directive = latest eligible
  question, announce exactly the questions settled in the terminal
  commit, `answer()` guard. Route: delegated (one writer).
- [x] **T5 Frontend** (4a31259) — directed-question status in Spanish, new
  rejection messages, protocol types. Route: delegated (one writer).
- [x] **T6 Integration scenarios, docs, close** (3330ec6, 77c2db2,
  24bfbf4; branch-wide verifier PASS) — FakeLLM end-to-end for
  the three areas, `docs/architecture.md`, README, final report. Route:
  delegated.
- [x] **T7 `.env.example`** — done by the user (permission rule blocks
  the agent); line given: `AGORA_MAX_BUDGET_EUR=100` with a comment
  (`Decimal > 0`, default 100, guard for `set_budget`).

## Checks

Backend: `timeout 600 poetry run pytest -q tests`, `poetry run ruff check
.`, `poetry run ruff format --check .`, `poetry run mypy`.
Frontend (`frontend/`): `npm test`, `npm run typecheck`, `npm run lint`,
`npm run build`.

Baseline (7ebc3ec): 873 passed / 2 skipped; ruff clean; 223 formatted;
mypy 212 files clean; frontend 303 tests, typecheck/lint/build ok.

## Delivery

Forecast ≈ 2.5–3.5k authored lines. Strategy `single-pr` kept from
previous phases; one work-unit commit (or more) per task.

## Progress

- Branch created from 7ebc3ec; exploration and baseline done.

- T1 implemented (commit f77250b; route: delegated, one writer).
  `persistence/sqlite/transaction.py`: `transaction(conn)` (BEGIN
  IMMEDIATE, rollback on any BaseException incl. cancellation, nested
  use refused with `NestedTransactionError`), `UnitOfWork` port.
  No-commit `insert_intervention` / `record_correction`;
  `DebateContext.persist_intervention`: plan corrections → one
  transaction (intervention + citations + correction rows + resolution
  moves) → publish after commit (event order unchanged). RED observed
  against the old source: `test_a_failure_between_the_turn_and_its_
  corrections_writes_nothing`, `test_a_failure_after_the_commit_keeps_
  turn_and_corrections`, `test_a_cancel_inside_the_transaction_keeps_
  nothing`, `test_a_crash_inside_the_transaction_recovers_consistently`
  (checkpoint_mismatch), transaction tests (ImportError). GREEN: 887
  passed / 2 skipped; ruff/format clean; mypy 215 files clean. Parent
  spot check: focused 14 passed. Assessment: risk high → independent
  verifier: **PASS** (no blocker/major). Limits: `pause` waits for the
  open transaction (busy timeout 5 s); same-connection exclusivity is
  documented, not lock-enforced.
- T1 verifier minor follow-ups (scheduled as T1b after T2, to avoid
  touching files T2 may edit): (1) cancellation while awaiting
  `commit()` stores the turn but `_settle` publishes
  `intervention.cancelled` (pre-existing window); (2) `BEGIN IMMEDIATE`
  outside the `try` (harmless today thanks to `_settle` rollback);
  (3) tests for stale plan re-check and failure on a second correction;
  (4) document the 5 s busy timeout.
- T2 launched (delegated, one writer) in parallel with the T1 verifier;
  interrupted by an API rate limit and resumed from its transcript.
- T2 implemented (commit 15a4268; route: delegated, one writer).
  Same-transaction record + effect for idle `moderator_message` /
  `change_topic` (`_store_moderation`) and `set_budget` (no-commit
  `SqliteBudgetRepository.write` + record `save`; live guard restored
  unless committed). Pending-first (`insert_pending` with
  `observed_status`, committed before the effect; settled after; ack
  after the settle commit) for start, stop, pause, resume,
  retry/skip_verification, and `moderator_message` while a run is live
  (settled inside the moderator-row transaction). Migration 16 rebuilds
  `moderator_commands` (`pending`, `observed_status`). Startup
  `settle_pending_commands` after `reconcile_interrupted_debates`:
  launch commands accepted iff observed is a launch source and the
  current status differs; pause iff current paused/pausing; stop iff
  stopped; a pending message never; otherwise rejected
  `command_interrupted` («El servidor se reinició antes de confirmar el
  comando; revisa el estado del debate.»). RED: collection ImportError
  (`settle_pending_commands`), then 20 failed / 3 passed with a stub
  (e.g. message applied despite failed record write; budget 0.9 vs
  0.5), v16 test, `PendingCommand` ImportError. GREEN: 914 passed / 2
  skipped; ruff/format clean (228); mypy 216 clean. Parent spot check:
  `test_command_durability.py` 24 passed. Assessment: risk high →
  independent verifier launched. Diff ≈ 1190 lines (≈ 385 tests), one
  work unit. Limits: see writer notes (message without a live run has
  no pending row; crash after message settle before `continue` →
  accepted + `interrupted`; effect exception leaves pending until
  restart; recovery reports `command_interrupted` instead of the
  guard's specific code).
- Engram mirror: writes blocked since the session resume (PreToolUse
  hook: "Claude host session registration could not be confirmed");
  T2+ mirror **pending**, resync when available.
- T1b launched (delegated, one writer) in parallel with the T2 verifier.
- T2 verifier: **FAIL** (1 major). Major: the socket cancels `_receive`
  while inside `commands.handle` (client disconnect / slow subscriber)
  → `_settle` never runs, row stays `pending`; a resent id gets an
  unstored `command_interrupted` for an applied effect and recovery
  later settles it `accepted` (two answers for one id). Minor: recovery
  false negatives (resume from interrupted, re-paused resume, retry
  failing again); `stop`/`pause` accepted on a status reached for
  another reason (cosmetic); `DebateNotFoundError` suppressed in
  `_settle` → ack without a durable record. Test gaps: in-process
  pending duplicate, handler cancellation. One scoped correction
  opened: **T2b** (delegated, one writer; files disjoint from T1b).
- T2b done (commit 9741e52). `handle` runs each command in its own
  service-held task awaited through `asyncio.shield` (caller
  cancellation only stops waiting); one settle rule
  `recovery.settled_command` shared by startup recovery and the
  service; effect exception/cancellation settles the pending row with
  it (stored) and re-raises; a leftover pending row is settled and
  stored, never re-applied; in-process duplicates replay the stored
  record; `DebateNotFoundError` on settle → `debate_not_found`
  rejection (no ack of a non-durable record); `shutdown(timeout=5)`
  wired in the app lifespan before `runner.shutdown`. RED: all 10 new
  tests in `test_command_cancellation.py` failed before the fix (row
  never settled, duplicate got `command_interrupted`, effect raising
  left pending, deleted debate acked `accepted`, missing `shutdown`).
  GREEN: 930 passed / 2 skipped (T1b edits in tree); ruff/format clean
  (229); mypy 217 clean. Parent spot check: cancellation + durability
  34 passed. Tested through the service (route unchanged). Recovery
  false negatives kept and documented (minor).
- T1b done (commit e684f82). `transaction.py`: BEGIN, block and commit
  in one `try`; BEGIN/commit awaited through `_settled()` (shielded;
  a cancelled caller waits for the queued statement, then re-raises —
  aiosqlite 0.22.1 runs queued requests even after the awaiter is
  cancelled); rollback only if `conn.in_transaction`; docstring covers
  cancellation and the 5 s busy timeout. `persist_intervention`: on
  cancellation after a stored turn, announces it and its corrections
  (the real gap: `_close_live` already announced the turn as completed
  but never its corrections). RED: cancel-during-BEGIN left
  `in_transaction`, cancelled commit returned before committing, stored
  turn's corrections unannounced; stale-plan and second-correction
  tests green on old code (guards). GREEN: 930 passed / 2 skipped;
  ruff/format clean (229); mypy 217 clean. Parent spot check: 20
  passed. Risk high; T1b is the scoped correction of a verified
  candidate → covered by the final branch-wide independent verifier in
  T6 (no extra loop).
- T3 launched (delegated, one writer).
- T3 implemented (commit 8b7f289; route: delegated, one writer; no
  migration). Protocol: trailing block
  `⟦METADATOS⟧{"correcciones":[{"ref":"V-…","tipo":"rectifica|reconoce"}]}`
  (sentinel case-insensitive, own line or inline). Stream:
  `MetadataSplitter` → `MarkerFilter` (legacy) → `WordLimiter`; partial
  sentinel prefix buffered; block > 2048 chars dropped. Strict JSON,
  single key, ≤ 10 entries, per-entry skip, malformed → nothing;
  parsed only when the stream was read to its end (cancelled → none).
  When the speaker has own contradicted claims the graph reads past the
  visible word limit (`collect_after_limit`) and adds
  `metadata_token_allowance` (24 + 20/entry, ≤ 10) to `max_tokens`.
  Wording gate removed (`RECTIFY_WORDING`, `ACKNOWLEDGE_WORDING`,
  `marker_sentence`, `has_wording`, `select_corrections`,
  `PositionedMarker`); eligibility unchanged, still in the T1
  transaction. Legacy inline markers filtered and non-resolving;
  historical rows untouched. Prompt: `VERIFICATION_RULES` rewritten;
  whole user message through `neutralize_metadata`. Fake responder:
  unusual wording + block. RED: block leaked into content/tokens;
  eligibility tests `AttributeError` (offset); collection ImportErrors.
  Intentionally changed pre-existing tests: wording-gate tests in
  `test_corrections.py`, `test_correction_stream.py`,
  `test_persistent_feedback.py`, `test_atomic_interventions.py`,
  `test_prompts`, `test_round_fact_check`, `test_fake_responder`.
  GREEN: 983 passed / 2 skipped; ruff/format clean (231); mypy 219
  clean. Parent spot check: 54 passed. Risk high → independent
  verifier launched. Limits: `max_tokens` cut mid-block → no
  correction; reading past the limit costs up to `max_tokens` (only
  with correctable claims); `llm/fake_responder` imports
  `orchestration.correction_stream`; `api/schemas.py:402` docstring
  still mentions markers.
- T4 launched (delegated, one writer) in parallel with the T3 verifier.
- T3 verifier: **PASS** (no blocker/major; 84 passed). Minor findings:
  lookalike sentinels (fullwidth, `[METADATOS]`) leak JSON/refs as
  visible text; code-fenced block leaves a dangling fence; bare
  `V-…` refs in prose are not filtered; duplicate JSON keys accepted
  (last wins); mid-text sentinel silently drops the tail; system prompt
  (operator-configured party/spokesperson fields) not neutralized;
  graph `correctable` also counts already-corrected claims (small,
  bounded extra cost); test gaps (allowance in `max_tokens`, overflow
  at graph level, text after block). The first four touch DoD #8
  (identifiers never leak) → scoped correction **T3b** (delegated, one
  writer, limited to `correction_stream.py`/`corrections.py` to stay
  disjoint from T4). System-prompt neutralization and `correctable`
  are deferred to T6 (graph/prompts overlap with T4).
- T3b done (commit c2e45a4). Sentinel variants: NFKC + upper-case
  per-char folding; `[fence] opener pad METADATOS pad closer [follow]`
  with openers `⟦ [ 【 « < <<`, closers `⟧ ] 】 » > >>`, pad ≤ 2;
  canonical `⟦METADATOS⟧` alone suffices, other variants only when
  followed (≤ 4 whitespace) by `{` or a fence; buffer ≤ 48 chars;
  `neutralize_metadata` defuses the same family. Fences before the
  sentinel are buffered and dropped; `parse_metadata` strips one
  leading/trailing fence. New `RefFilter` (between `MarkerFilter` and
  `WordLimiter`) removes bare / bracketed `V-<hex 6..64>` refs with
  word-boundary rules; refs do not count as words. Duplicate JSON keys
  rejected (`object_pairs_hook`); text after the block → warning, no
  resolution. RED: 31 of 52 new tests failed before the change. GREEN:
  focused 127 passed; full suite 1052 passed / 2 skipped / 1 failed
  (`test_migrations_are_idempotent`, caused by T4's in-progress
  migration), ruff 1 E501 in T4's `graph.py`, format clean (237), mypy
  225 clean — both failures re-checked after T4 commits. Parent spot
  check: 127 passed. Limits: a variant without `{`/fence stays visible
  by design; whitespace normalization minimal (`Dos (,) refs.`).
- T4 implemented (commit a7dbcfc; route: delegated, one writer; 21
  files, ≈ 715 test lines). `debate/questions.py` states pending →
  answered | cancelled | unanswerable (forward-only, once). Every
  accepted `moderator` message with one `addressed_to` party is a
  question; row written in the `_store_moderation` transaction
  (re-checks non-terminal). Feasibility `question_feasible` (from DB):
  no round yet, or round < `config.rounds`, or current round not
  completed with party turns < `max_interventions_per_round` and target
  turns < `per_agent_cap`; else rejected `question_unanswerable` («La
  pregunta no se puede programar: con los límites actuales del debate
  (rondas e intervenciones por ronda) el partido destinatario ya no
  tiene ningún turno posible.»), nothing written. `select_speaker`:
  directive = target of the latest pending question. A turn answers
  the latest pending question of its speaker preceding its sequence,
  captured by id at prompt time, marked in the T1 transaction. The
  prompt quotes the question. Terminal settle inside
  `SqliteDebateRepository.update_status` (stopped/failed → cancelled
  `debate_stopped`/`debate_failed`; finished → unanswerable
  `no_turns_left`); startup `settle_terminal_questions`. Migration 17
  `directed_questions` + backfill (historical: first later target turn
  answers; may share one response). API: `directed_questions` in
  detail/snapshot; event `question.updated` (creation, answer,
  terminal). RED: collection `ModuleNotFoundError`, v17 table missing;
  with wiring disabled 9 behavioural tests failed; startup sweep test
  failed. GREEN: 1054 passed / 2 skipped; ruff clean; format 238;
  mypy 226 clean (T3b's two in-progress failures resolved). Parent
  spot check: 15 passed. Risk high → independent verifier launched.
- T5 launched (delegated, one writer; frontend only) in parallel.
- T4 verifier: **PASS** with 2 majors (19 passed). Terminal outcome
  guaranteed (every terminal write goes through `update_status`;
  recovery writes only non-terminal statuses). Majors: (1)
  `question_feasible` checks each question alone → in the final round
  competing questions oversubscribe the remaining turns and end
  `unanswerable` instead of being rejected; `directive_question` picks
  the latest pending even if its target is at cap → `decide` ends the
  round `all_spoke`, starving older eligible questions; (2) the check
  runs before `transcript_lock` and outside the write transaction (only
  non-terminal re-checked) → stale acceptance. Minors: late-committed
  questions settled in the terminal commit are not announced;
  `answer()` trusts the id (no debate/target filter); backfill may give
  two historical questions one response (kept, documented); test gaps.
  Scoped correction **T4b** opened (delegated, one writer; disjoint
  from T5).
- T5 done (commit 4a31259; route: delegated, one writer; 17 files,
  ≈ 300 test lines). Types `DirectedQuestion`, optional
  `DebateDetail.directed_questions`, `QuestionUpdatedEvent`; reducer
  `directedQuestions` (snapshot replaces, `question.updated` upserts by
  id with the `seq` cursor, ordered by `created_at`, id); pure
  `debate/questions.ts` (`questionStatusView`, `questionFor`,
  `pendingQuestionCount`); Spanish labels «Pendiente de respuesta»,
  «Respondida · Ver respuesta», «Cancelada: el debate se detuvo / el
  debate falló / … / sin motivo indicado», «Sin respuesta posible con
  los límites actuales del debate», «Preguntas pendientes: N»; unknown
  status → no line (never a code). Historical bare `V-<hex>` refs
  render as the finding label/link (`findingRef`), not raw. RED:
  missing module, reducer `directedQuestions` undefined, bare-ref and
  container tests failing. GREEN (`frontend/`): 325 tests (16 files),
  typecheck/lint exit 0, build ok. Parent spot check: 325 passed. Risk
  high → covered by the T6 branch-wide independent verifier (includes
  the historical bare-ref label vs DoD #8).
- T4b done (commit 08c0658). `question_feasible(…, pending, *,
  round_closed)`: capacity over the open round + later rounds —
  `total = later·max_per_round (+ free in the open round)`, `own =
  later·cap (+ min(cap − target turns, free))`; accept iff pending to
  target + 1 ≤ own and all pending + 1 ≤ total (exact in the final
  round, conservative across rounds: capacity, not order). Re-checked
  inside the `_store_moderation` BEGIN IMMEDIATE transaction (all reads
  inside), under `transcript_lock` in a live run with
  `round_closed=ctx.round_ending` (set when `decide` returns
  `EndRound`, cleared on `begin_round`/`reopen_round`). Directive =
  latest pending question whose target is eligible. `update_status`
  returns the questions it settled (`UPDATE … RETURNING`) and exactly
  those are announced. `answer(…, debate_id, speaker)` guarded. RED: 6
  new tests failed (accepted vs rejected ×2, missing code, wrong round,
  no announcement, TypeError). Changed: `test_a_question_created_
  during_a_turn_is_not_resolved_by_it` (final status),
  `test_finish_leaves_unanswered_questions_unanswerable` (rewritten as
  the documented residual case). GREEN: 1060 passed / 2 skipped; ruff
  clean; format 238; mypy 226 clean. Parent spot check: 21 passed.
  Limits: `round_ending` race has no dedicated test.
- T6 done (route: delegated, one writer; three commits).
  - 3330ec6: party name/description, display name, style, traits and
    roster neutralized with `neutralize_metadata` (not the whole
    system prompt: trusted `VERIFICATION_RULES` carry the real
    sentinel); `correctable` excludes `corrected` claims
    (`acknowledged` still counts). RED: sentinel injected through a
    persona field; allowance granted with only corrected claims
    (120 tokens). Overflow guard test green on old code (guard).
  - 77c2db2: `tests/integration/test_phase41_reliability.py`, 10
    scenarios through the real app/REST/WS: crash image (SQLite backup
    API while the correction insert is held) → restart consistent →
    resume corrects once; stop + disconnect → resent id replays
    `accepted`; leftover pending at restart settled (pause accepted,
    resume `command_interrupted`); question answered / rejected beyond
    capacity / survives pause-resume-restart / cancelled on stop;
    structured correction with unusual wording, no `⟦`/`METADATOS`/
    `V-`/`RECTIFICO`/`correcciones` in tokens, completions, REST or
    snapshot; invalid block; legacy marker. Deterministic: 12
    consecutive module runs, all green. No product bug found.
  - 24bfbf4: `docs/architecture.md` Phase 4.1 index and sections,
    migrations 16–17, REST/WS fields/events, rejection codes, settings,
    known limitations; stale Phase 4 statements replaced; `schemas.py`
    docstring fixed; README note. Anchors: 76 links, 0 broken. Docs
    state `AGORA_MAX_BUDGET_EUR` is in `.env.example` (user's edit).
  - GREEN after the last commit: 1073 passed / 2 skipped; ruff clean;
    format 239; mypy 227 clean; frontend 325 passed, typecheck/lint
    exit 0, build ok. Parent spot check: integration module 10 passed.
- Branch-wide independent verifier launched (covers T1b, T5, T6 and
  cross-commit interactions against the definition of done);
  interrupted by an API rate limit and resumed from its transcript.
- Branch-wide verifier: **PASS** on code (no blocker/major in
  7ebc3ec..24bfbf4); DoD 1–10, 13, 14 MET; docs spot-check 5/5;
  `_settled()`, prompt neutralization, `correctable`, reducer checked.
  It could not observe mypy/frontend before handing back → run by the
  parent (table below). Minor findings (kept, documented): second
  cancellation during `_announce_stored` may republish
  `intervention.completed` (frontend dedupes by id);
  `update_status` uses a plain `commit()` (a cancelled terminal commit
  is visible only on the next snapshot); feasibility guarantees
  capacity, not order; `FINDING_REF` also labels `V-<hex>` typed by the
  moderator (rendered unchanged).

## Verification evidence (close, HEAD 24bfbf4)

| Command | Result |
|---------|--------|
| `poetry run pytest -q tests` | 1073 passed, 2 skipped (T6 writer and branch verifier, 102 s) |
| `poetry run ruff check .` | All checks passed |
| `poetry run ruff format --check .` | 239 files already formatted |
| `poetry run mypy` (parent) | Success: no issues found in 227 source files |
| `npm test` (parent, `frontend/`) | 325 passed (16 files) |
| `npm run typecheck` (parent) | exit 0 |
| `npm run lint` (parent) | exit 0 |
| `npm run build` (parent) | built ok |
| `tests/integration/test_phase41_reliability.py` (parent) | 10 passed; 12 consecutive green runs (writer) |
| Internal anchors in `docs/architecture.md` | 76 links, 0 broken |

## Definition of done

| # | Item | Evidence | Commits |
|---|------|----------|---------|
| 1 | Intervention + correction persistence atomic | `test_atomic_interventions.py`, `test_transaction.py`, integration `test_a_crash_between_a_turn_and_its_corrections_recovers_consistently` | f77250b, e684f82 |
| 2 | Commands durably deduplicated | `test_command_durability.py`, `test_command_cancellation.py`, integration `test_a_command_sent_before_a_disconnect_replays_its_stored_result` | 15a4268, 9741e52 |
| 3 | Crash recovery without inconsistent command states | `settle_pending_commands` / `settled_command` tests, integration `test_a_restart_settles_leftover_pending_commands` | 15a4268, 9741e52 |
| 4 | Every accepted directed question terminal | `test_directed_questions.py` (stop/fail/finish, startup sweep, late-committed announce), integration `test_stopping_cancels_a_pending_question` | a7dbcfc, 08c0658 |
| 5 | Directed questions respect limits | capacity + stale re-check tests, integration `test_a_question_beyond_the_remaining_turns_is_refused` | a7dbcfc, 08c0658 |
| 6 | Statuses visible to the moderator (Spanish) | `frontend/src/debate/questions.test.ts`, reducer and container tests | 4a31259 |
| 7 | Structured metadata instead of fixed phrases | `test_correction_metadata.py`, `test_correction_eligibility.py`, integration `test_a_structured_correction_resolves_the_claim_without_leaking` | 8b7f289, c2e45a4, 3330ec6 |
| 8 | Identifiers never leak into the transcript | `test_correction_leaks.py`, integration token/content/REST/snapshot scan; historical bare refs rendered as the existing finding label | c2e45a4, 4a31259 |
| 9 | Existing correction records compatible | `parse_markers` tests, legacy-marker tests, migrations 16/17 do not touch correction tables | 8b7f289, c2e45a4 |
| 10 | Streaming and persistence consistent | streamed == persisted tests at every chunk size, cancelled-commit announce tests | e684f82, 8b7f289, c2e45a4 |
| 11 | `.env.example` updated | done by the user (agent blocked by permission rules); line `AGORA_MAX_BUDGET_EUR=100` with comment; **uncommitted user change** | — |
| 12 | All backend and frontend checks pass | Verification evidence above | all |
| 13 | End-to-end FakeLLM tests succeed | `test_phase41_reliability.py` (10), `test_phase4_moderation.py` | 77c2db2 |
| 14 | No paid LLM requests | `tests/conftest.py` `_no_external_calls`; FakeLLM / `ScenarioLLM` only | all |

## Migrations

- 16: rebuild `moderator_commands` with status `pending` and
  `observed_status` (historical rows preserved).
- 17: `directed_questions` + backfill of historical directed messages.

## Known limitations (Phase 4.1)

Also recorded in `docs/architecture.md` → Known limitations.

- Command recovery can report a false negative (`command_interrupted`)
  for a resume/retry that ran and was interrupted/paused/failed again,
  and uses the generic code instead of the guard's specific one.
- A crash after a mid-turn message settles but before the `continue`
  relaunch leaves `accepted` + `interrupted`.
- Writers on other connections wait for an open transaction (5 s busy
  timeout); same-connection exclusivity is documented, not enforced.
- `update_status` commits without `_settled`: a cancelled terminal
  commit is announced only by the next snapshot.
- A second cancellation during the post-commit announce may republish
  `intervention.completed` (frontend dedupes by id).
- Question feasibility guarantees capacity, not order, across rounds;
  an accepted question can still end `unanswerable`. The `round_ending`
  race has no dedicated test.
- The historical backfill may give two old questions the same response.
- Corrections depend on the model emitting the metadata block; a
  `max_tokens` cut mid-block loses it; reading past the word limit
  costs extra output tokens (only with correctable claims).
- Sentinel lookalikes not followed by `{` or a fence stay visible;
  whitespace normalization around removed refs is minimal.
- `llm/fake_responder` imports `orchestration.correction_stream`.

## Decisions for the user

- Structured correction protocol = trailing in-band metadata block
  (the LLM abstraction is plain text only); no provider structured
  output.
- Pending-first records for task-effect commands, settled by one
  shared rule (startup recovery and in process).
- Directed questions are rejected up front by a capacity bound
  (conservative across rounds) rather than raising any limit.
- Historical bare `V-…` refs are shown as the existing finding label
  rather than hidden.
- `.env.example` (user-owned) must be committed by the user; the docs
  already describe `AGORA_MAX_BUDGET_EUR` as present in it.

## Phase 4.1 commits (`git log 7ebc3ec..HEAD`)

| Commit | Message |
|--------|---------|
| f77250b | fix(persistence): persist interventions and their corrections atomically |
| 15a4268 | fix(moderation): record moderator commands atomically with their effects |
| 9741e52 | fix(moderation): settle moderator commands even when the client disconnects |
| e684f82 | fix(persistence): make the transaction helper cancellation-safe |
| 8b7f289 | feat(debate): structured correction metadata instead of fixed wording |
| c2e45a4 | fix(debate): keep correction identifiers out of the visible transcript |
| a7dbcfc | feat(moderation): directed questions always reach a terminal outcome |
| 4a31259 | feat(frontend): show directed-question status to the moderator |
| 08c0658 | fix(moderation): accept directed questions only within remaining turn capacity |
| 3330ec6 | fix(debate): neutralize configured prompt fields and count only correctable claims |
| 77c2db2 | test(moderation): end-to-end phase 4.1 reliability scenarios |
| 24bfbf4 | docs: document phase 4.1 moderation reliability |
| (this) | docs: record phase 4.1 close evidence |

## Engram mirror

Pending: writes blocked since the session resume (PreToolUse hook
"Claude host session registration could not be confirmed"). Recorded
in Engram: feature doc creation and T1. Resync T2–T6 and the close
when writes work again.

## Next step

Phase 4.1 is closed. Phase 5 requires explicit authorization. Push,
pull request (`single-pr`) and merge are the user's decisions.
