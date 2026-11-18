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

### Budget (T4)

- `set_budget {max_cost_eur}`: server-side validation (> committed ledger
  total incl. reservations, finite, ≤ a sane cap); persisted in
  `debates.config` + `budget_changes` history; never resumes by itself.

### Natural-language corrections (T5)

- Markers stay the internal protocol but are removed deterministically
  from the stream by a buffered filter (well-formed markers only), so
  streamed and persisted `content` match. Resolution additionally
  requires an explicit natural-language rectification/acknowledgement in
  the same intervention. Relationships persisted in
  `intervention_corrections`. Historical marker content stays readable
  (frontend chips kept for old rows).

### Documentary metadata (T6)

- Speaker passage header reuses the verifier's `SourceContext` formatting:
  title, party, publication date / «desconocida», effective date, version,
  page/section, citation id; bounded by the existing context limits.

## Tasks

- [x] **T1 Transition table + command protocol** — explicit transitions,
  `pausing`, command ids, dedupe table, ack/reject, ordering lock, stale
  validation; existing commands migrated. Route: delegated (one writer;
  2+ non-trivial files: domain, persistence, orchestration, API).
- [ ] **T2 Pause / resume** — cancel active generation, mid-round resume,
  resume from paused/interrupted, recovery, budget re-check, cost of
  cancelled calls. Route: delegated (one writer).
- [ ] **T3 Moderator messages, directed questions, topic changes** —
  backend + prompts + tests. Route: delegated (one writer).
- [ ] **T4 Budget increase + verification controls integration** —
  backend + tests. Route: delegated (one writer).
- [ ] **T5 Natural-language corrections** — stream filter, resolution
  rules, relation table, compatibility. Route: delegated (one writer).
- [ ] **T6 Document metadata in speaker context** — Route: delegated.
- [ ] **T7 Frontend** — controls, display, acks, reconnect. Route:
  delegated (one writer).
- [ ] **T8 Integration scenarios, docs, close**. Route: delegated.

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
- T1 done (commit COMMIT_T1). RED observed: the new/changed test modules
  failed at collection (`ImportError` for `InvalidStatusTransitionError`,
  `agora.debate.commands`, `PAUSED_MESSAGE`, `orchestration.commands`);
  the first full run hung on the WS ack tests and was stopped. GREEN:
  `pytest -q tests` 704 passed, 2 skipped; `ruff check .` clean;
  `ruff format --check .` clean; `mypy` no issues (191 files).
  `docs/architecture.md` not updated yet (outside T1 surface; T8).

## Next step

T2 (pause / resume).
