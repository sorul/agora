# Phase 4 — Human moderation and debate control

## Objective

Give the human moderator reliable control over a running debate: pause /
resume (including cancelling an active generation), moderator messages to
all parties or one party, topic changes, budget increases, and the Phase
3.1 verification decisions inside one command protocol. Display
natural-language corrections without technical markers and show document
dates/versions to spokespersons. Phase 5 is out of scope.

## Problem / current state (exploration, 624263d)

1. No explicit transition table: statuses change via `DebateContext.set_status`
   (graph.py:150) and runner `_settle` (runner.py:448); guards only in
   `_prepare` (runner.py:267). `paused` (budget) has no resume path.
2. Continuations restart the graph at a round boundary only (`start_round`,
   `next_sequence`, `_replay` graph.py:472); no mid-round resume.
3. Stop = `task.cancel()`; partial text discarded, `intervention.cancelled`
   published, open round closed `cancelled` (runner.py:495-510).
4. WS `_parse` (debate_socket.py:165) accepts only bare `{type}` for
   start/stop/retry/skip: no payload, no command id, no dedupe, no ack.
5. `CoordinatorState.moderator_directive` + `ModeratorPriorityRule` exist
   but are never set. `InterventionKind.MODERATOR` exists and verification
   already ignores it; `interventions.speaker_id` has no FK.
6. `max_cost_eur` lives in `debates.config` JSON with no update path;
   `BudgetGuard.max_cost_eur` is mutable, seeded in `_prepare`.
7. Retrieval query = `ctx.debate.topic` + last intervention (grounding.py:65);
   no notion of a current topic.
8. Correction markers stream visibly and are persisted in `content`.
9. Speaker passage header (`orchestration/prompts.py:_render_passage`) lacks
   dates/version; verifier already formats them (`_temporal_meta`).

## Scope (authorized: Phase 4 only)

Lifecycle + transition table, pause/resume (mid-round), moderator messages
(all / directed), topic changes, budget increase, command protocol
(ids, dedupe, ack/reject, ordering), verification controls integrated,
natural-language corrections, document metadata in speaker context,
frontend controls/display, migrations, tests, docs. No Phase 5.

## Constraints

- Preserve architecture, REST/WS envelopes and Phase 3.1 decisions
  (`awaiting_verification`, WS commands, structured correction ids
  internally, grouping by `source_title` + party, budget-exhausted
  verification waits for the moderator).
- Schema only via new migrations (latest 11 → 12…). Historical rows and
  LangGraph checkpoints stay readable.
- All LLM calls via `MeteredLLMClient`; `web_search_enabled = False`.
  No paid LLM calls; tests use `FakeLLM` / scripted fakes.
- Never modify `references/`. Python: 2 spaces, single quotes, typed,
  ≤80 cols. Run pytest on `tests/` (never repo root). UI and prompts in
  Spanish; code/docs in English.
- Branch `feat/phase-4-human-moderation` from `main` (624263d). Delivery
  `single-pr` (as in every previous phase). RDD off (global).
- The uncommitted `.env.example` change and `.atl/` belong to the user;
  never stage them.

## Design decisions (proposed, refined per task)

### Lifecycle (T1–T2)

- Persisted statuses: `created`, `running`, `pausing`, `paused`,
  `awaiting_verification`, `interrupted`, `stopped`, `finished`, `failed`.
  "Budget exhausted" stays `paused` with `status_reason`
  `budget_exhausted` / `pricing_unavailable` (historical rows already use
  it; no redundant status); moderator pause uses reason `moderator_pause`.
- `pausing` is persisted while the active task is being cancelled; startup
  recovery maps `pausing` → `paused` (never resumes).
- One explicit transition table in `debate` domain; every status write goes
  through it; invalid transitions are rejected (typed error), same-state
  requests are idempotent no-ops where meaningful (pause while paused).
- Terminal: `stopped`, `finished`, `failed`. Stop allowed from running,
  pausing, paused, awaiting_verification, interrupted.
- Resume allowed from `paused` (any reason, budget re-checked first) and
  `interrupted` (unless `checkpoint_mismatch`). Never automatic.
- LangGraph: keep the existing continuation model (fresh invocation with a
  resume point + `_replay` from persisted interventions) instead of
  `interrupt()` / `Command(resume=…)`: an interrupt cannot stop an active
  model stream, the runner already cancels tasks explicitly, and the
  persisted transcript is the source of truth. Extended to resume
  mid-round: `initialize` reopens the open round (round status `paused`)
  and replays its interventions; completed interventions are never
  regenerated, a cancelled one is not counted.

### Commands (T1)

- Client messages gain `command_id` (client-generated, ≤64 chars) and an
  optional `payload`; legacy bare `{type}` start/stop/retry/skip keep
  working.
- Table `moderator_commands(debate_id, command_id, type, payload, status,
  code, created_at, settled_at)`, UNIQUE(debate_id, command_id): a
  duplicate id replays the stored ack, never re-applies.
- Per-debate lock serializes command handling (ordering, no concurrent
  resume). Validation against the current persisted status; optional
  `expected_status` rejects stale commands (`stale_command`).
- Ack: `command.accepted` / `command.rejected {command_id, type, code,
  message}` sent after the state change is persisted.

### As implemented (T1)

- Table: `agora.debate.lifecycle` (`TRANSITIONS`, `TERMINAL_STATUSES`,
  `STOPPABLE_WITHOUT_TASK`, `can_transition`, `ensure_transition`,
  `sources_of`); typed `InvalidStatusTransitionError` in
  `debate.errors`. Beyond the proposal, existing flows need
  `created→stopped|failed` (cancel/crash before the graph marks
  `running`) and `awaiting_verification→failed` (internal error in a
  skip). Same-state writes are allowed for every non-terminal status
  (they only replace the reason: retry sets `running` twice); terminal
  statuses accept nothing, not even themselves.
- Enforcement: `SqliteDebateRepository.update_status` guards atomically
  (`UPDATE … WHERE status IN sources_of(target)`), so every
  `DebateContext.set_status` (graph + runner `_settle`) and the runner's
  task-less stop go through it; recovery calls `ensure_transition` for
  its targets. `add` still stores any initial status (fixtures, history);
  old rows of every status stay readable.
- Recovery: `pausing` → `paused` keeping its reason (`moderator_pause`
  when none), pending ledger rows → `incomplete`, pending verifications
  → `failed`/`interrupted`, rounds untouched, `debate.status` published,
  never resumed.
- Stop without a task: `paused`, `awaiting_verification`, `interrupted`
  (and a leftover `pausing`) → `stopped`/`moderator_stop`; open rounds
  closed `cancelled` with `round.completed`. `created`/terminal still
  answer `not_running`.
- Commands: `debate.commands.ModeratorCommand` / `CommandRecord`;
  `orchestration.commands.ModeratorCommandService` (one per app, on
  `app.state.commands`) is the single entry point in front of the
  runner: per-debate `asyncio.Lock`, dedupe, `stale_command`, runner
  guards, record. Rejection messages (Spanish) moved there
  (`REJECTION_MESSAGES`). Migration 12 `moderator_commands` (CHECK on
  status, UNIQUE(debate_id, command_id), FK cascade).
- Acks after persistence: `stop` waits for the task to record `stopped`;
  `start`/`retry`/`skip` wait for the run's first persisted status
  (`DebateContext.status_persisted`, `DebateRunner.wait_status_change`).
- Acks are NOT bus events (`seq: null`, sender only): the socket already
  reserves `seq: null` for replies to one connection, a broadcast ack
  would reach clients that did not send the command, and the state change
  it confirms is already broadcast as `debate.status` with a `seq`.
  Catalogued as `ConnectionMessageType` in `orchestration.events`.
- Malformed message with a valid `command_id` → `command.rejected
  invalid_message`, not recorded; invalid `command_id` itself → legacy
  `error invalid_message`. Unknown keys are ignored (legacy clients).
  `pause`/`resume` are not recognized yet (T2).
- Known limit: a crash between applying and recording a command loses
  its record; a retried duplicate is then validated afresh.

### As implemented (T2)

- Commands `pause` / `resume` added to `CommandType`/`COMMAND_TYPES`;
  new rejection codes `not_resumable`, `budget_exhausted` (Spanish
  messages in `REJECTION_MESSAGES`); `invalid_message` lists them.
- Pause (`DebateRunner.pause`): only a run with a live, unsettled,
  not-already-cancelling task. `running→pausing` (reason
  `moderator_pause`) is persisted on a separate connection, then the task
  is cancelled with no await in between (the task cannot write another
  status first; a status write racing it is refused by the lifecycle
  guard and the task still sees `CancelledError`). Cancel reason
  `moderator_pause` (`_Run.stop_reason: CancelReason`): `_settle`
  publishes the already-persisted `pausing`, closes the live
  intervention (`intervention.cancelled {reason: moderator_pause}`,
  partial text never stored), keeps the open round **`running`** (no
  `RoundStatus.PAUSED`, no migration: same shape as a budget pause and a
  recovered `pausing→paused`), persists `paused`/`moderator_pause` and
  publishes no `error` event. The metered client already settles the cut
  stream as `incomplete` in its `finally`. If the task ended without
  recording it, `pause` itself completes `pausing→paused`. Already
  `pausing`/`paused` (any reason) → accepted no-op; anything else →
  `not_running`. Ack after `paused` is persisted (`pause` awaits the
  task).
- Pause during a round verification: the runner calls
  `RoundFactCheckStage.cancel_as_pause()` before cancelling; the cut
  attempt is stored `paused` with error `moderator_pause` (instead of
  `cancelled`, which is final). Claims are only written by a successful
  attempt, so nothing partial is kept.
- Resume (`DebateRunner.resume`, task like `start`): allowed from
  `paused` (any reason) and `interrupted` unless the reason contains
  `checkpoint_mismatch` (`not_resumable` otherwise). Budget re-check in
  `_prepare` with the guard seeded from the ledger: refused
  (`budget_exhausted`) when `remaining <= 0` or below a lower bound of
  the next call (one intervention's max output tokens at the cheapest
  known participant price; the exact estimate depends on the prompt, so
  a resume that passes may still pause again at its first call).
- Resume point (`_resume_point`, from the persisted rounds): highest
  round not `completed` (`running` after a pause, `cancelled` after a
  crash) → `initial_state(start_round=N, resume_round=True,
  next_sequence=max+1)`; `initialize` calls `reopen_round` (new
  `RoundRepository.reopen_round`: same row back to `running`, publishes
  `round.started {resumed: true}`) and `_replay(include_open=True)`
  replays the open round's interventions too (counts, caps, pending
  replies, last speaker). Highest round `completed` → `running`, then
  `RoundFactCheckStage.resume`: a `paused`/`moderator_pause` verification
  gets a new attempt (Phase 3.1 retry semantics, interventions never
  regenerated); a missing one runs normally; a `failed` or budget-paused
  one raises `VerificationAwaitingDecision` → `awaiting_verification`
  (the moderator decides retry/skip explicitly — the safest choice, same
  rule as crash recovery); settled → next round, or `finished` after the
  last. No rounds yet → round 1.
- Concurrency: the service lock serializes resumes; the first relaunches
  and is acked after `running` is persisted, the second hits the runner
  `_runs` guard → rejected `already_running` (same `command_id` →
  replayed ack). Startup and WS reconnect never resume (tested).
- LangGraph evaluation (installed langgraph 1.2.22): `interrupt()` raises
  `GraphInterrupt` only where a node calls it (cooperative), so it
  cannot stop a model stream awaiting inside `speak`; and
  `Command(resume=…)` re-executes the interrupted node from its start
  (documented in `langgraph.types.interrupt`), which would regenerate the
  cut intervention. The runner already cancels tasks explicitly and the
  transcript is the source of truth, so the continuation model (fresh
  invocation, thread_id = debate_id, new optional state key
  `resume_round` read with `.get`) was kept; old checkpoints stay
  compatible.
- Notes for T3/T4: a moderator message received while generating can
  reuse `pause` mechanics minus the status change (persist the message,
  cancel with a dedicated cancel reason, then relaunch through the
  `resume` path: the open round is reopened and replayed, so a moderator
  intervention persisted in it is part of the transcript and only needs
  `_replay` to derive `moderator_directive`). `set_budget` makes a
  `budget_exhausted` resume pass `_ensure_budget`.

### Moderator messages / topics (T3)

- Moderator message = intervention `kind='moderator'`, `speaker_id
  'moderator'`, optional `addressed_to` party, `message_kind`
  (`question`, `clarification`, `challenge`, `instruction`). Never counted
  against party caps, never a claim source, never evidence.
- Received while generating: cancel the active generation (pause
  mechanics), persist the message, continue. While paused: persist only.
- Directed speaker: derived from the transcript at replay (latest
  moderator message addressed to a participating party not yet answered)
  → `moderator_directive`. Invalid / non-participating party → rejected
  (`invalid_recipient`).
- Topic change = moderator intervention `kind='topic_change'` with the new
  topic; current topic = latest change or debate topic; retrieval query
  and recent-memory window use the current topic and interventions after
  the transition; unresolved corrections remain in feedback.

### As implemented (T3)

- Domain: `InterventionKind.TOPIC_CHANGE` (new), `MODERATOR_SPEAKER_ID`
  `'moderator'`, `MODERATOR_KINDS`, `ModeratorMessageKind`
  (`question`|`clarification`|`challenge`|`instruction`),
  `Intervention.message_kind` / `refers_to_intervention_id` /
  `is_party_turn`. `agora.debate.moderation`: payload parsing
  (`parse_moderator_message`: `text` trimmed 1..2000, `addressed_to`,
  `message_kind` default `question`, `refers_to_intervention_id`;
  `parse_topic_change`: `topic` trimmed 1..2000, same bound as the
  initial question) raising `ModeratorInputRejectedError('invalid_payload',
  <Spanish message>)`, plus pure transcript rules `current_topic`,
  `pending_directive`, `pending_message_for`.
- Persistence: migration 13 adds `interventions.message_kind` and
  `refers_to_intervention_id` (NULL for old rows). Topic changes are
  moderator rows of kind `topic_change` (content = new topic), not a
  table: one ordered transcript, already in REST/snapshot, no join.
- Commands `moderator_message`, `change_topic` (`CommandType`); new
  rejection codes `invalid_payload` (specific message), `invalid_recipient`
  (unknown id or a catalog party not in this debate), `invalid_reference`
  (not a party intervention of this debate), `not_running` (`created`
  or terminal). Accepted statuses (both commands): `running`, `pausing`,
  `paused`, `awaiting_verification`, `interrupted`; outside `running`
  they persist only (status untouched; the next continuation reads the
  transcript). Every check runs before anything changes (an invalid
  message never cuts a turn).
- Row: `speaker_id 'moderator'`, sequence = next free (max + 1, or past
  the sequence reserved for a turn in progress), round = latest round
  number (0 before any round). Announced with the existing
  `intervention.completed` (envelope fits: same row shape, `event_seq`
  stored, `_forward` dedupe by id and snapshot/REST already list
  interventions in order); no `started`/`token` events. REST detail and
  snapshot expose the rows plus `current_topic` (latest change, else the
  question); historical debates unchanged (`current_topic` = question).
- Running debate (`DebateRunner.moderate`): `DebateContext` gets a
  `transcript_lock` and `turn_sequence` (reserved by `select_speaker`
  when it selects a speaker, cleared when the turn is persisted).
  Message while a turn is open (selected or streaming): cancel reason
  `moderator_message` (`intervention.cancelled {reason}`, partial never
  stored, metered call settled `incomplete`, round left open, no status
  write), wait for the task, persist the message, relaunch with new
  internal action `continue` (= resume path without the `paused`
  guard/budget re-check; status stays `running`, only a same-state
  `running` is republished; no `pausing`/`paused`). Message between turns
  (round end, verification, retry/skip) and topic changes at any time:
  persisted under the lock without cancelling (a topic change while a
  turn streams lands right after it and applies from the next turn —
  chosen over cancelling to keep the turn already paid for). Exactly
  once: service lock + command dedupe (tested with concurrent
  duplicates).
- Directed turns: `select_speaker` re-derives `moderator_directive`
  from the transcript every turn (`pending_directive`: latest unanswered
  message addressed to one party; an older unanswered one surfaces after
  the newer is answered), so relaunches, resumes and continuations
  agree. Addressed-to-all messages never direct a turn. Cap rule:
  **deferral** — `ModeratorPriorityRule` still requires eligibility, so a
  party at its per-round cap (or a full round) answers at the first turn
  of the next round (the directive survives `start_round` because it is
  re-derived); after the last round it stays unanswered. Moderator rows
  never enter `_replay` counts (no cap, no `max_interventions`).
- Memory/prompts (`orchestration.memory.select_turn_memory`, rows before
  the turn's own sequence): `memory_recent_interventions` now counts party
  turns (identical for debates without moderator rows); after a topic
  change at most 2 earlier turns are carried; up to 3 moderator messages
  inside the window plus the speaker's unanswered directed one. Prompts:
  «Mensajes del moderador» section (kind, recipient, referenced
  intervention), `MODERATOR_RULES` in the system prompt only when there is
  moderator input (never evidence, never a citable source, untrusted, the
  addressed speaker answers), directed turn instruction; after a change
  «Tema actual del debate (fijado por el moderador): …» plus a note with
  the previous topic. Moderator text/topic neutralized
  (`moderator_text`: tags, `[F/E n]`, correction markers, single line).
  Retrieval query = current topic + latest post-change turn (moderator
  rows never); feedback topic tokens use the current topic; unresolved
  contradictions still selected.
- Verification: claim extraction skips every moderator row
  (`is_party_turn`). Recovery: a checkpoint `next_sequence` between the
  highest party turn + 1 and the highest row + 1 is consistent (new
  `RecoveryStore.max_party_sequence`), so moderator rows written between
  turns never cause `checkpoint_mismatch`.
- Notes for T4/T5/T7: frontend renders `intervention.completed` rows with
  `speaker_id == 'moderator'` (not a participant) and `kind` `moderator`
  (`message_kind`, `addressed_to[0]`, `refers_to_intervention_id`) or
  `topic_change` (`content`); `intervention.cancelled.reason` may be
  `moderator_message` (the debate stays `running`); detail/snapshot
  `current_topic`. Sends `{type: 'moderator_message', command_id,
  payload: {text, addressed_to?, message_kind?,
  refers_to_intervention_id?}}` and `{type: 'change_topic', command_id,
  payload: {topic}}`; rejections carry a Spanish `message`. T5's stream
  filter must keep `moderator_text` neutralization for moderator input.

### Budget (T4)

- `set_budget {max_cost_eur}`: server-side validation (≥ committed ledger
  total incl. reservations, finite, ≤ a sane cap); persisted in
  `debates.config` + `budget_changes` history; never resumes by itself.

### As implemented (T4)

- Command `set_budget {max_cost_eur}` (`CommandType`), payload parsed by
  `agora.debate.budget.parse_budget` → `invalid_payload` with a Spanish
  message: a JSON number only (int/float; bool, string, null refused;
  a NaN literal parses as float and is refused as not finite), > 0, at
  most 4 decimals (`BUDGET_DECIMALS`: a ten-thousandth of a euro), at
  most `Settings.max_budget_eur` (new setting, default 100 €, env
  `AGORA_MAX_BUDGET_EUR`). Floats are converted through `repr`
  (shortest form, `2.5` not `2.4999…`).
- Committed (`budget_below_committed`, message states the amount): the
  ledger total of the debate over every accounting status (`actual`,
  `estimated`, `pending` worst cases, `incomplete` estimates; the same
  sum `_prepare` seeds the guard's `spent` with) or, while a run is
  live, `max(ledger, guard.spent + guard.reserved)` (new
  `BudgetGuard.committed`). A limit equal to the committed amount is
  accepted (remaining 0); lowering is allowed down to it.
- Accepted statuses: every non-terminal one (`created`, `running`,
  `pausing`, `paused`, `awaiting_verification`, `interrupted`);
  terminal → `not_running`. `created` is accepted because changing the
  limit before starting is harmless. Never resumes, pauses or changes the
  status (tested for paused and awaiting).
- Live run (`DebateRunner.set_budget`): `DebateContext.budget` exposes
  the run's guard; `BudgetGuard.set_limit` re-checks against its own
  committed and changes the limit synchronously (no await between check
  and change, so no reservation slips past), the context's `debate`
  copy gets the new config, and the guard is put back if the write
  fails. Ordering against other commands comes from the T1 service lock.
- Persistence: migration 14 `budget_changes(id, debate_id, previous_eur,
  new_eur, committed_eur, command_id, created_at)` (decimal text, FK
  cascade, index on `(debate_id, id)`; plain INTEGER PRIMARY KEY, no
  AUTOINCREMENT, so no `sqlite_sequence` table). New
  `SqliteBudgetRepository.apply` writes `debates.config.max_cost_eur`
  and the history row in one transaction guarded by `status NOT IN
  terminal` in the same `UPDATE`; `list_changes`.
- Event `budget.updated` (new `EventType`): `max_cost_eur`,
  `previous_eur`, `committed_eur`, `remaining_eur` (decimal strings,
  remaining never negative), `command_id`. `cost.updated` already
  carried `max_cost_eur` from the live guard, so it reflects the change
  from the next call on. Snapshot/REST detail: `costs.max_cost_eur` /
  `remaining_eur` come from the updated config; new
  `budget_changes: [{previous_eur, new_eur, committed_eur, command_id,
  created_at}]`. Round verifications already exposed `error` (`budget`)
  and `attempts` (Phase 3.1); unchanged.
- Verification controls: `retry_verification` / `skip_verification`
  already went through the T1 service (command id, dedupe,
  `expected_status`, acks); tested again together with `set_budget`
  (retry after a budget refusal: interventions and speaker calls
  unchanged, claims not duplicated, attempts `1 paused budget`, `2
  completed`). Skip stays `skipped`, never verified (Phase 3.1 tests).
- Metered audit: the only `LLMClient` orchestration receives is the one
  `_prepare` builds with the run's guard; speakers (`graph.speak`) and
  the fact-check stage (claim extraction + verification) use it; the
  coordinator is deterministic and memory summaries make no LLM call.
  Test: lowering the live limit to the committed amount right after a
  round ends makes that round's verification refused (`budget`) before
  any verifier call.
- Notes for T7: send `{type: 'set_budget', command_id, payload:
  {max_cost_eur: <number>}, expected_status?}`; rejections
  `invalid_payload`, `budget_below_committed`, `not_running`,
  `stale_command`; listen to `budget.updated`; snapshot
  `budget_changes` and `costs`. A `paused/budget_exhausted` debate needs
  `set_budget` then `resume`; an `awaiting_verification` one with round
  error `budget` needs `set_budget` then `retry_verification`.

### Natural-language corrections (T5)

- Markers stay the internal protocol but are removed deterministically
  from the stream by a buffered filter (well-formed markers only), so
  streamed and persisted `content` match. Resolution additionally
  requires an explicit natural-language rectification/acknowledgement in
  the same intervention. Relationships persisted in
  `intervention_corrections`. Historical marker content stays readable
  (frontend chips kept for old rows).

### As implemented (T5)

- Filter (`orchestration.correction_stream`): `MarkerFilter` removes only
  well-formed markers (`MARKER`, the Phase 3.1 regex moved there and
  re-used by `corrections`) plus one whitespace character right after
  them; a hand-written prefix scanner (`re` has no partial matching)
  buffers only while the text since a `[` can still become a marker, at
  most `MARKER_MAX_CHARS` (96; the minimal 64-digit marker is 78). A
  non-marker releases its first char and rescans the rest, so lookalikes
  (`[F1]`, `[RECTIFICO V-ab12]`, `[CORRIJO …]`, unclosed, too long) pass
  through byte for byte. `flush` releases an unterminated buffer as text
  at stream end; a cancelled turn drops it with its partial text.
- Placement: `CorrectionStream` = filter → `WordLimiter` in `graph.speak`
  (replaces the bare limiter); tokens published == `content` persisted
  (tested with 3-char chunks). Word limit counts **visible words only**
  (markers are removed before counting); markers after the limit are
  dropped. Each extracted marker keeps its offset in the visible text.
- Wording rule (`orchestration.corrections.select_corrections`): the
  marker's sentence (previous sentence end → next `[.!?…]`+space or
  newline; a marker at a boundary belongs to the following sentence),
  case/accent-folded, whole-word lexicon. `corrected` needs
  `RECTIFY_WORDING` (rectifico, rectificar, corrijo, corregir, retiro,
  me equivoqué, me he equivocado, estaba equivocado/a, no es correcto lo
  que dije, no era correcto, no es cierto lo que dije); `acknowledged`
  accepts `ACKNOWLEDGE_WORDING` (reconozco, admito, acepto que) or
  rectifying wording. Unbacked markers are logged and ignored; then
  strongest valid marker per ref; Phase 3.1 rules unchanged (own claim,
  contradicted, completed earlier round, forward-only).
- Persistence: migration 15 `intervention_corrections(debate_id,
  intervention_id, claim_id, ref, kind, created_at, UNIQUE(intervention_id,
  claim_id))`, CHECK on kind, FK cascade on debate and intervention,
  **no FK on `claim_id`** (re-saving a round deletes/re-inserts claims
  under the same ids), extra `debate_id` to list without a join, implicit
  rowid order (no AUTOINCREMENT). `apply_correction` writes the row and
  the resolution in one transaction; a row is written for every accepted
  marker even when the claim's resolution does not move (e.g. a repeated
  rectification), `claim.resolved` only when it moves. `resolve_claim`
  kept (shared internals).
- Historical rows: no backfill; old `content` keeps its markers and
  `parse_markers` still reads it; already-resolved claims untouched
  (migration test).
- Prompt: rule tells the speaker to put the internal marker right before
  a natural-language correction sentence (Spanish examples), that it is
  invisible, never alone, never the ref inside the sentence, and has no
  effect without explicit wording. No speaker `PROMPT_VERSION` exists
  (only the fact-checker's), so nothing to bump. Feedback quotes and
  moderator text were already defused (`_CORRECTION_LIKE` →
  `(RECTIFICO V-…)`), and the filter only runs on model output.
- Fake responder unchanged in output (`[RECTIFICO V-…] Rectifico: …`),
  which now exercises the full path.
- API: `InterventionOut.corrections: [{claim_id, ref, kind}]` (REST
  detail and WS snapshot via `load_debate_detail`); `claim.resolved`
  unchanged (`resolution` already is the kind); `intervention.completed`
  unchanged (corrections are applied after it).
- Known limit: markers live only in memory between persisting the
  intervention and applying corrections; a crash in between loses the
  resolution (the visible sentence stays).
- Notes for T7: render `content` as-is for new rows; link via
  `corrections[].claim_id/ref` and live `claim.resolved
  {resolved_by_intervention_id}`; keep chips only for historical rows
  whose `content` still has markers (`corrections` empty).

### Documentary metadata (T6)

- Speaker passage header reuses the verifier's `SourceContext` formatting:
  title, party, publication date / «desconocida», effective date, version,
  page/section, citation id; bounded by the existing context limits.

### As implemented (T6)

- Shared formatter: `SourceContext` moved to `knowledge.models`
  (re-exported from `verification.models`); `knowledge.metadata` gains
  `source_context(document, corpus)` (also used by the verifier's
  `_source`) and `format_source_metadata(source, clean)`, the verifier's
  former `_temporal_meta` (removed). Output text is byte-identical for
  validated data, so the fact-check `PROMPT_VERSION` stays
  `fact-check-v2` and cache fingerprints are unchanged; title/version
  are additionally clipped to their validated maxima (200/60).
- Header format (speaker):
  `[F1] (archivo: p.pdf, página: 3, sección: S, partido: PSOE,
  publicado: 2023-05-10, versión: v2, vigente desde: 2023-06-01,
  fuente: «Programa electoral»)`. Publication date and version always
  shown (`desconocida` when unknown, consistent with the verifier);
  effective date and title only when known; the filename is always kept
  (it is what citations show), the title is added when present.
- Lookup: `EvidencePassage.source`; `grounding.attach_sources` runs one
  `DocumentLookup.list_documents` per turn (skipped with no passages);
  missing row → `None` (unknown), lookup error → logged, evidence kept.
  `DebateContext.documents` is the runner's `SqliteDocumentRepository`,
  shared with the fact-check stage. Qdrant untouched.
- Size: passage texts stay capped by `retrieval_max_context_chars`;
  header filename/section are flattened and clipped to 200, party label
  to 64, so each header ≤ `PASSAGE_HEADER_MAX_CHARS` (900); tested
  worst case and whole-block budget.
- Prompt: `TEMPORAL_RULES` in the documentary system prompt (never invent
  dates/versions, old documents are historical evidence and not false,
  qualify old programmes with their date, name the version cited when
  several are retrieved); untrusted-data rule kept.
- Fake responder: party regex reads the first `partido:` field followed
  by `,` or `)` (the field is no longer last).
- Citation validation unchanged (same `F1..Fn` markers).

### As implemented (T7)

- Protocol (`frontend/src/debate/protocol.ts`): `CommandRequest` union of
  the 9 commands, `ClientCommand` = request + `command_id` +
  optional `expected_status`; `newCommandId()` uses
  `crypto.randomUUID` with a `c-<time>-<random>` fallback (both match
  `[A-Za-z0-9_-]{1,64}`). New events `budget.updated`,
  `command.accepted`, `command.rejected` (`seq: null`), `round.started
  {resumed?}`. Types: `pausing`, `topic_change`, `MODERATOR_SPEAKER_ID`,
  `message_kind`, `refers_to_intervention_id`, `corrections`,
  `current_topic`, `budget_changes`.
- Hook (`useDebateSocket`): one `send(request)` returns the command id
  or `null`; `expected_status` (the status the moderator saw) only on
  state changes (start, stop, pause, resume, retry/skip verification);
  messages, topic and budget carry none (valid in several statuses, a
  stale rejection would only add friction). Never queued: not sent →
  `stop_not_sent` / `decision_not_sent` / new `command_not_sent`
  connection alert. `interrupted` is no longer terminal for reconnects
  (it can be resumed).
- Reducer: `pendingCommands` by id, settled only by its ack (a status
  change never settles it); an ack for an id not pending (duplicate
  replay, previous connection) is ignored; rejected → `error` notice
  with the server's Spanish message + `lastCommand`; accepted →
  `lastCommand` («Confirmado por el servidor: …»). A snapshot drops
  pending commands and reports them as `unknown` («Se perdió la conexión
  antes de confirmar …»); snapshot interventions are deduplicated by id.
  `budget.updated` updates `costs`, `debate.config` and `budgetChanges`;
  `currentTopic` from `current_topic` (else the question) and live
  `topic_change` rows; `claim.resolved` also appends the correction to
  the resolving intervention (corrections arrive after
  `intervention.completed`).
- Controls (`debate/controls.ts` pure + presentational
  `components/ModeratorControls.tsx`, wired in `DebateContainer`;
  `StopButton` removed): availability mirrors the server rules (pause:
  `running`; resume: `paused` or `interrupted` without
  `checkpoint_mismatch`; stop/messages/topic: non-terminal except
  `created`; budget: non-terminal). Lifecycle buttons wait while any
  lifecycle command is pending; stop needs an explicit «Confirmar:
  detener debate» (distinct from pause). Message: text, «Destinatario»
  (Todos + participating parties only, chip «→ Partido» in the party
  color), «Tipo de mensaje». Topic and budget forms. Inputs are kept
  until the server accepts the command (matched by command id). Budget
  validation mirrors `parse_budget` (> 0, ≤ 4 decimals, comma or dot)
  plus ≥ committed (`costs.total_eur`). One `role="status"` line
  announces pending («Enviando «Pausar»… esperando confirmación del
  servidor.») and accepted/unknown outcomes. The panel is hidden for
  terminal debates. Verification retry/skip stay in
  `RoundVerificationPanel` but use the same command/ack path (pending
  from `pendingControls(...).decision`).
- Display: `interventionViews` returns `TranscriptView` (`role` `party`
  | `moderator` | `topic`); moderator rows render as a neutral dashed
  `ModeratorMessageCard` («Moderador», kind label, recipient chip with
  text, link to the referenced intervention); topic changes as an inline
  «Nuevo tema: …» divider. Status bar: `Pausando…` label and
  explanation, `moderator_pause` reason, resume hint for `interrupted`,
  «Presupuesto restante», «Interviene» (speaking party), «Tema actual»
  (only when it differs from the question). Corrections: chips
  «Rectificación de V-…» / «Reconocimiento de V-…» linking to
  `#finding-<claim_id>` under the unchanged content; historical marker
  chips kept in `richText.ts`, and a correction whose marker is still in
  the content is not repeated as a chip.
- Backend contract gaps found (not worked around): (1) the server cap
  `AGORA_MAX_BUDGET_EUR` is not exposed (defaults/detail), so the client
  cannot validate the upper bound (server answers `invalid_payload`);
  (2) during a live run the server's committed amount may exceed
  `costs.total_eur` (guard reservations), so a client-valid amount can
  still be `budget_below_committed`; (3) a repeated rectification whose
  resolution does not move writes a correction row but no
  `claim.resolved`, so its chip appears only after a reload.

### As implemented (T8a — contract gaps)

- Cap: `DebateDefaultsOut.max_budget_cap_eur` (GET defaults, from
  `DebateRunner.max_budget_eur` via new `api.dependencies.get_runner`)
  and `costs.max_budget_cap_eur` in REST detail / WS snapshot. Frontend
  `validateBudgetInput(raw, committed, cap)` refuses above it («El
  presupuesto no puede superar el máximo permitido por el servidor
  (… €).»); unknown cap (older server) is left to the server. The
  reducer keeps `max_budget_cap_eur` across `cost.updated` (only
  snapshots carry it).
- Committed: new `DebateRunner.committed_eur(debate_id)` (live guard's
  spent + reserved, `None` without a run); `CostsOut.committed_eur` =
  `max(ledger, live)` and `remaining_eur` now computed from it (equal to
  before without a live run); `cost.updated.committed_eur` =
  `max(total, guard.committed)`; `budget.updated.committed_eur` also
  updates `costs.committed_eur` in the reducer. The budget form uses
  `costs.committed_eur ?? total_eur` for its lower bound and display.
- Corrections: new bus event `correction.recorded {intervention_id,
  claim_id, ref, kind}` for every row stored for an intervention (read
  back with `list_corrections`, so only persisted rows are announced),
  published after any `claim.resolved` of that intervention. Chosen over
  extending `claim.resolved` (whose contract is "the resolution moved")
  and over changing the `apply_correction` port. Not filtered by the
  socket's `intervention.*` snapshot dedupe; the reducer adds it once
  per intervention and claim (shared `withCorrection`).

### As implemented (T8b — integration scenarios)

- `tests/integration/test_phase4_moderation.py` (11 scenarios, ≈ 5.5 s)
  through the real app, REST and WS: `ScenarioLLM` (FakeLLM + Spanish
  responder) patched in as `build_inner_llm`, with `threading.Event`
  holds for speaker streams (after the first word) and fact-check calls,
  plus `fail_checks`. Scenarios: multi-round documentary debate with
  verification; pause mid-turn → resume (cut turn never stored, round
  reopened, no regeneration); moderator message between rounds (held
  verification) reaching round 2's prompt; directed question (addressed
  party speaks next); topic change (retrieval log hashes: question, then
  the new topic); budget exhaustion → `set_budget` (no auto resume) →
  resume; verification failure → retry (claims once, round-1 turns
  unchanged, snapshot == REST) and → skip; reconnect mid-turn (snapshot +
  live completions = transcript, one moderator row, partial + tokens =
  content, `seq` monotonic); duplicate command ids applied once; restart
  with a leftover `pausing` → `paused`, never resumed, explicit resume
  finishes.
- Races found in the first draft were test-side only (clearing a hold
  before the command's ack; counting the late `start` ack); fixed by
  waiting for the command's own ack while held. No product bug found.

## Tasks

- [x] **T1 Transition table + command protocol** — explicit transitions,
  `pausing`, command ids, dedupe table, ack/reject, ordering lock, stale
  validation; existing commands migrated. Route: delegated (one writer;
  2+ non-trivial files: domain, persistence, orchestration, API).
- [x] **T2 Pause / resume** — cancel active generation, mid-round resume,
  resume from paused/interrupted, recovery, budget re-check, cost of
  cancelled calls. Route: delegated (one writer).
- [x] **T3 Moderator messages, directed questions, topic changes** —
  backend + prompts + tests. Route: delegated (one writer; 2+
  non-trivial files: domain, persistence, graph, runner, prompts, API).
- [x] **T4 Budget increase + verification controls integration** —
  backend + tests. Route: delegated (one writer; 2+ non-trivial files:
  domain, billing, persistence, runner, service, API).
- [x] **T5 Natural-language corrections** — stream filter, resolution
  rules, relation table, compatibility. Route: delegated (one writer).
- [x] **T6 Document metadata in speaker context** — Route: delegated
  (one writer; 2+ non-trivial files: knowledge, grounding, prompts,
  verifier, runner).
- [x] **T7 Frontend** — controls, display, acks, reconnect. Route:
  delegated (one writer; 2+ non-trivial files: protocol, hook, reducer,
  controls, components, container). Commits `8512ab5`, `7bd220b`,
  `3df8da0`.
- [x] **T8 Integration scenarios, docs, close**. Route: delegated.
  - [x] T8a contract gaps (cap, live committed, `correction.recorded`)
    — commit `5d40de9`.
  - [x] T8b integration scenarios — commit `7aacfd0`.
  - [x] T8c `docs/architecture.md`, README and close — commit
    `fd9e268` (route: delegated, one writer; docs only).

## Checks

Backend: `poetry run pytest -q tests`, `poetry run ruff check .`,
`poetry run ruff format --check .`, `poetry run mypy`.
Frontend (`frontend/`): `npm test`, `npm run typecheck`, `npm run lint`,
`npm run build`.

## Delivery

Forecast: well above 400 authored lines (≈3–4k). Strategy `single-pr`
kept from previous phases; work-unit commits per task on the branch.

## Progress

- Branch created from `main` 624263d; exploration done.
- T1 done (commit b10f6b6). RED observed: the new/changed test modules
  failed at collection (`ImportError` for `InvalidStatusTransitionError`,
  `agora.debate.commands`, `PAUSED_MESSAGE`, `orchestration.commands`);
  the first full run hung on the WS ack tests and was stopped. GREEN:
  `pytest -q tests` 704 passed, 2 skipped; `ruff check .` clean;
  `ruff format --check .` clean; `mypy` no issues (191 files).
  `docs/architecture.md` not updated yet (outside T1 surface; T8).

- T2 done (commit 1773067; route: delegated, one writer). RED
  observed: `tests/orchestration/test_pause_resume.py` failed at
  collection (`ImportError: DebateBudgetExhaustedError`) before any
  implementation. The verification-pause, WS and `reopen_round` tests
  were written after the implementation (no RED observed for them).
  A first WS test version was flaky under full-suite load (the short
  fake debate could finish before the pause landed); fixed with slower
  fake streams in that module. GREEN: `pytest -q tests` 723 passed,
  2 skipped (4 consecutive full runs); `ruff check .` clean;
  `ruff format --check .` clean; `mypy` no issues (194 files).

- T3 done (commit 9a46253; route: delegated, one writer). RED
  observed only for the recovery rule
  (`test_moderator_rows_unknown_to_the_checkpoint_are_no_mismatch`
  failed with `server_crash:checkpoint_mismatch` against the T2
  `recovery.py`); every other new test was written after the
  implementation (no RED observed). GREEN: `pytest -q tests` 748 passed,
  2 skipped; `ruff check .` clean; `ruff format --check .` clean; `mypy`
  no issues (199 files). Diff ≈ 880 src + 1000 test lines (one work
  unit: messages and topic changes share the transcript/lock/memory
  machinery).

- T4 done (commit 045576b; route: delegated, one writer). RED
  observed retroactively: the tests were written after the
  implementation, then run against the pre-T4 source (src reverted,
  new modules moved away): collection failed (`ModuleNotFoundError:
  agora.persistence.sqlite.budget_repository`, `ImportError` for
  `agora.debate.budget` / `BudgetBelowCommittedError`). One test
  assumption was wrong and fixed: a `budget_exhausted` resume can pass
  the lower-bound precheck and pause again at its first call (as T2
  documented), so the test asserts "pauses again, no new turn" instead
  of a rejection. GREEN: `pytest -q tests` 795 passed, 2 skipped; new
  budget tests stable over 3 extra runs; `ruff check .` clean;
  `ruff format --check .` clean; `mypy` no issues (206 files).

- T5 done (commit bbb45e1; route: delegated, one writer). RED
  observed: with `correction_stream.py` moved away (it was drafted
  first) the new/changed modules failed at collection
  (`ModuleNotFoundError: agora.orchestration.correction_stream`,
  `ImportError: InterventionCorrectionOut`); against the pre-T5 source
  7 tests failed behaviourally (natural-corrections streaming/word
  limit/cancel, `apply_correction`, v15 migration, table list, round
  fact-check first reply). One pre-existing test hardcoded the latest
  migration (`== (14,)`) and was relaxed. GREEN: `pytest -q tests` 840
  passed, 2 skipped; `ruff check .` clean; `ruff format --check .`
  clean; `mypy` no issues (209 files). Diff ≈ 1200 lines (≈ 470 src,
  rest tests): one work unit (filter, resolution and table share one
  path).

- T6 done (commit fcbf95c; route: delegated, one writer). RED
  observed: `tests/orchestration/test_speaker_metadata.py` failed at
  collection (`ImportError: format_source_metadata`) before any
  implementation; the runner wiring test was additionally confirmed RED
  with `documents=ctx.documents` removed from the speak node. One
  pre-existing expectation changed intentionally
  (`test_evidence_block_lists_passages_with_metadata`: header gains
  `publicado/versión: desconocida`). GREEN: `pytest -q tests` 860
  passed, 2 skipped; `ruff check .` clean; `ruff format --check .`
  clean; `mypy` no issues (210 files). Diff ≈ 190 src + 530 test lines.

- T7 done (commits 8512ab5 protocol/acks, 7bd220b controls panel,
  3df8da0 display; route: delegated, one writer). RED observed per work
  unit before implementation: 14 failing reducer/hook tests (commands,
  budget, interrupted reconnect); controls/panel test modules failing
  at collection (missing `controls.ts` / `ModeratorControls.tsx`); 14
  failing display tests (topic, moderator views, corrections, status
  bar). Pre-existing tests changed intentionally: wire shapes now carry
  `command_id`/`expected_status`, stop needs confirmation, stop is
  available while `awaiting_verification`, `interrupted` keeps
  reconnecting, the rejected-decision test uses `command.rejected`.
  GREEN (`frontend/`): `npm test` 297 passed (15 files; baseline 231);
  `npm run typecheck` clean; `npm run lint` clean (exit 0);
  `npm run build` ok. Diff ≈ 2700 added / 160 removed lines over 24
  files (about half tests).

- T8a/T8b done (commits 5d40de9 contract gaps, 7aacfd0 integration;
  route: delegated, one writer). RED observed for `correction.recorded`
  (`test_every_recorded_correction_is_announced` failed with the
  `corrections.py` change stashed); the cap/committed tests and the
  integration scenarios were written alongside the implementation (no
  RED observed). Pre-existing expectation changed intentionally: GET
  defaults gains `max_budget_cap_eur`. Integration module stable over
  13 consecutive runs after the hold/ack race fix. GREEN: `pytest -q
  tests` 873 passed, 2 skipped; `ruff check .` clean; `ruff format
  --check .` clean; `mypy` no issues (212 files); `frontend/`: `npm
  test` 303 passed, `typecheck` clean, `lint` exit 0, `build` ok.

- T8c done (commit fd9e268; route: delegated, one writer; docs only,
  no `src/`, `frontend/src/` or `tests/` change). `docs/architecture.md`
  gains the Phase 4 index and sections Debate lifecycle, Pause and
  resume, Moderator command protocol, Moderator messages and topic
  changes, Budget changes, Natural-language corrections, Document
  metadata in speaker passages, Moderator controls; migrations 12–15,
  REST/WS fields and events, settings (`AGORA_MAX_BUDGET_EUR`), known
  limitations and deferred items updated; every statement checked
  against the cited modules. README: UI controls paragraph and WS
  command examples (the README env table only lists Phase 2/2.1
  settings, so the cap is mentioned in the text; `.env.example` not
  edited). No TDD exception needed beyond "docs only": structural check
  = internal anchors (60 links, 0 broken).

## Verification evidence (T8c close, after fd9e268)

| Command | Result |
|---------|--------|
| `timeout 600 poetry run pytest -q tests` | 873 passed, 2 skipped in 72.41 s |
| `poetry run ruff check .` | All checks passed |
| `poetry run ruff format --check .` | 223 files already formatted |
| `poetry run mypy` | Success: no issues found in 212 source files |
| `npm test` (`frontend/`) | 15 files, 303 tests passed |
| `npm run typecheck` | exit 0 |
| `npm run lint` | exit 0 |
| `npm run build` | built ok |
| Internal anchors in `docs/architecture.md` | 60 links checked, 0 broken |

## Definition of done

| # | Item | Evidence (tests) | Commits |
|---|------|------------------|---------|
| 1 | Pause / resume safely | `test_pause_mid_stream_discards_the_partial_and_keeps_the_round`, `test_resume_continues_the_round_without_repeating_turns`, `test_repeated_pause_and_resume_never_duplicates_turns`, `test_concurrent_resumes_relaunch_once`, `test_pause_during_verification_resumes_only_the_verification`, integration `test_pause_mid_turn_then_resume_finishes_without_regenerating` | b10f6b6, 1773067 |
| 2 | State survives restarts | `test_a_pausing_debate_becomes_paused_and_is_never_resumed`, `test_resume_after_a_restart_continues_the_cut_round`, `test_moderator_rows_unknown_to_the_checkpoint_are_no_mismatch`, `test_a_paused_debate_is_not_resumed_by_a_restart_or_reconnect`, integration `test_a_restart_never_resumes_a_paused_debate` | 1773067, 9a46253, 7aacfd0 |
| 3 | Moderator interventions during and between rounds | `test_message_mid_generation_cuts_the_turn_and_continues`, `test_message_between_rounds_cancels_nothing`, `test_message_to_all_while_paused_is_persisted_only`, integration `test_moderator_message_between_rounds_reaches_the_next_round` | 9a46253 |
| 4 | Questions target individual participating parties | `test_directed_question_is_answered_next_then_dynamic`, `test_invalid_recipients_and_references_are_rejected`, `test_a_directed_party_at_its_cap_answers_in_the_next_round`, integration `test_directed_question_makes_the_addressed_party_speak_next` | 9a46253 |
| 5 | Topic changes | `test_topic_change_steers_retrieval_and_prompts`, `test_topic_change_while_streaming_applies_from_the_next_turn`, `test_memory_after_a_topic_change_favors_the_new_topic`, integration `test_topic_change_moves_the_retrieval_query_to_the_new_topic` | 9a46253 |
| 6 | Budget increases let paused debates continue | `test_exhausted_budget_then_set_budget_and_resume_finishes`, `test_increase_is_persisted_announced_and_never_resumes`, `test_below_committed_is_rejected_with_the_amount`, `test_live_committed_amount_is_exposed`, integration `test_budget_exhaustion_then_set_budget_and_resume` | 045576b, 5d40de9 |
| 7 | Verification failure controls functional | `test_raise_budget_then_retry_verifies_without_regenerating`, `test_a_lowered_live_limit_refuses_the_verifier`, integration `test_failed_verification_then_retry_keeps_claims_once`, `test_failed_verification_then_skip_continues_unverified` | b10f6b6, 045576b, 7aacfd0 |
| 8 | Commands validated and deduplicated | `test_allowed_transitions`, `test_rejected_transitions_raise_a_typed_error`, `test_concurrent_duplicates_apply_once`, `test_a_duplicate_id_replays_the_ack_without_reapplying`, `test_a_stale_command_is_rejected`, `test_malformed_commands_with_an_id_are_rejected`, `test_duplicate_set_budget_is_applied_once`, integration `test_duplicate_command_ids_are_applied_once` | b10f6b6, 045576b |
| 9 | Natural-language corrections without visible markers | `test_streamed_and_persisted_text_match_without_markers`, `test_rectification_wording_after_the_marker_corrects`, `test_a_marker_without_wording_resolves_nothing`, `test_apply_correction_records_the_relationship_and_resolves`, `test_every_recorded_correction_is_announced`, `test_v15_keeps_historical_marker_content_and_resolutions`; frontend «lists the corrections of new interventions as views», «adds a recorded correction once, even without a resolution» | bbb45e1, 5d40de9, 3df8da0 |
| 10 | Document dates/versions in agent evidence context | `test_speaker_header_shows_the_publication_date`, `test_unknown_date_is_explicit_and_never_invented`, `test_effective_date_and_version_are_shown`, `test_speaker_and_verifier_share_the_metadata_text`, `test_passage_header_is_bounded`, `test_documentary_system_prompt_has_temporal_rules` | fcbf95c |
| 11 | Factual verification operational | `test_verification_costs_are_metered_and_counted`, integration `test_documentary_debate_runs_every_round_with_verification`, Phase 3.1 suites (`tests/orchestration/test_round_fact_check.py`, `tests/verification/test_fact_checker.py`) green | 7aacfd0 |
| 12 | Streaming, persistence and cost accounting consistent | `test_streamed_and_persisted_text_match_without_markers`, `test_the_word_limit_counts_visible_words`, `test_moderator_rows_are_acked_announced_and_in_the_snapshot`, `test_set_budget_is_acknowledged_announced_and_in_the_snapshot`, integration `test_reconnect_mid_debate_rebuilds_the_state_from_the_snapshot` (partial + tokens = content, `seq` monotonic) | bbb45e1, 5d40de9, 7aacfd0 |
| 13 | Backend and frontend tests pass | See [Verification evidence](#verification-evidence-t8c-close-after-fd9e268): 873 passed / 2 skipped; 303 frontend tests | all |
| 14 | Complete FakeLLM integration scenarios | `tests/integration/test_phase4_moderation.py` (11 scenarios through the real app, REST and WS) | 7aacfd0 |
| 15 | No paid LLM calls | Suite-wide `_no_external_calls` guard (`tests/conftest.py`: loopback sockets only, no real model), `test_builds_fake_backend_by_default`, `test_web_search_cannot_be_enabled`, `test_build_metered_llm_wires_settings`; integration uses `ScenarioLLM` (FakeLLM) | all |

The brief's list has 15 items (not 20); all 15 are mapped above.

## Known limitations (Phase 4)

Also recorded in `docs/architecture.md` → Known limitations.

- Resume budget precheck is a lower bound: a resume that passes it may
  pause again (`budget_exhausted`) at its first call.
- The internal `continue` relaunch after a moderator message skips the
  budget precheck (the metered pre-call guard still applies).
- `interrupted` with `checkpoint_mismatch` cannot be resumed.
- Marker resolution is lost if the process crashes between persisting
  an intervention and applying its corrections.
- A crash between applying a command and recording it loses the dedupe
  record (a retried duplicate is validated afresh).
- The per-debate command lock dict of `ModeratorCommandService` is never
  cleaned.
- The correction lexicon is Spanish-only and deterministic; a marker
  without lexicon wording is ignored, wording without a marker is not
  detected.
- A repeated rectification whose resolution does not move emits
  `correction.recorded` but no `claim.resolved`.
- A directed question after the addressed party's last possible turn
  stays unanswered.
- A topic change during a turn applies from the next turn.
- Version grouping is still by `source_title` + party.
- `publicado: desconocida` wording kept in speaker headers for
  consistency with the verifier.
- `AGORA_MAX_BUDGET_EUR` is not in `.env.example` (user-owned file);
  documented in `docs/architecture.md` and the README.

## Phase 4 commits (`git log 624263d..HEAD`)

| Commit | Message |
|--------|---------|
| b10f6b6 | feat(debate): explicit lifecycle and moderator command protocol |
| 4ac4f0c | docs: record phase 4 T1 evidence |
| 1773067 | feat(debate): moderator pause and mid-round resume |
| 2c55ee8 | docs: record phase 4 T2 evidence |
| 9a46253 | feat(debate): moderator messages, directed questions and topic changes |
| e15eef2 | docs: record phase 4 T3 evidence |
| 045576b | feat(debate): moderator budget changes with live guard update |
| a4b6303 | docs: record phase 4 T4 evidence |
| bbb45e1 | feat(debate): natural-language corrections with internal markers filtered from the stream |
| c9fb5f7 | docs: record phase 4 T5 evidence |
| fcbf95c | feat(debate): document dates and versions in the spokesperson evidence context |
| 3ff5838 | docs: record phase 4 T6 evidence |
| 8512ab5 | feat(frontend): moderator command protocol with ids, acks and pending state |
| 7bd220b | feat(frontend): moderator controls panel for pause, resume, stop, messages, topic and budget |
| 3df8da0 | feat(frontend): show moderator messages, topic changes and natural-language corrections |
| 16aaf0b | docs: record phase 4 T7 evidence |
| 5d40de9 | feat(moderation): expose budget cap and live committed amount, announce every recorded correction |
| 7aacfd0 | test(moderation): end-to-end phase 4 scenarios over the real app and WebSocket |
| c1ddb4e | docs: record phase 4 T8a and T8b evidence |
| fd9e268 | docs: document phase 4 human moderation |
| (this) | docs: record phase 4 close evidence |

## Next step

Phase 4 is closed. Phase 5 requires explicit authorization. Push, pull
request (`single-pr`) and merge are the user's decisions.
