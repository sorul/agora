# Moderator-controlled end of round

## Objective

The moderator decides when a round (a question) ends, with an "End round"
button that forces the close. The fixed limits `rounds` and
`max_interventions_per_round` are removed from the debate configuration.

## Why

The numeric caps force a debate to stop at a point the moderator did not
choose. Round = question: closing a round runs its verification and the
next round starts.

## Scope

- Backend: new moderator command `end_round` (WS + command service +
  runner), handled by the graph as a forced `EndRound`. Natural endings
  (`all_spoke`, `no_eligible_speaker`) stay.
- Remove `rounds` and `max_interventions_per_round` from `DebateConfig`,
  API schemas, graph (`done`, `recursion_limit`), runner and coordinator.
  Stored configs with those keys must keep loading (unknown keys ignored).
- Frontend: remove both fields from setup form/types/fixtures; add the
  End round button to the moderator controls.
- Docs (`docs/architecture.md`, WS docstring) and tests updated.

## Constraints

- Debate end stays with the existing `stop` command and budget guard.
- Do not touch or commit the unrelated WIP in
  `frontend/src/containers/DebateContainer.tsx` (pre-existing diff).
- Conventional commits, no AI attribution.

## Tasks

- [x] T1 Backend: `end_round` command + graph forced close
- [x] T2 Backend: remove rounds / max_interventions_per_round limits
- [x] T3 Frontend: End round button; remove both setup fields
- [x] T4 Docs, full checks, close
- [x] T5 Paused `end_round` verifies the round at once and stays paused

## Progress / evidence

- T1 (commit 832f4c5, route: delegated direct): `end_round` command,
  runner `end_round`, graph forced `EndRound(moderator_ended)`. RED:
  `tests/orchestration/test_end_round.py` failed on the missing
  `DebateRunner.end_round`; GREEN: 5 tests + WS test pass; full backend
  suite 1436 passed, 2 skipped. Semantics: running = cut the turn like a
  moderator message and relaunch with the round forced to end; paused =
  the open round is completed at once, the debate stays paused and
  `resume` verifies it and starts the next round (durable through the
  persisted rounds).
- T1 commit 832f4c5, T2 commit 06f1554, T3 commit 8757886.
- T2 (route: delegated direct): removed `rounds` and
  `max_interventions_per_round` from `DebateConfig`, API schemas, graph
  (`done`, finish node, `RECURSION_LIMIT` = 1e9), coordinator (per-agent
  cap, `max_interventions`), runner (start > rounds, finish in resume),
  directed-question feasibility (`question_unanswerable` removed: with no
  limits every question is answerable). RED: `test_rounds_keep_starting_
  until_the_moderator_stops` and the legacy-config tests failed before.
  Stored configs with the old keys load (domain + migration tests).
  Test harness: `run_until` (orchestration) and the WebSocket
  `install_round_stop` shim stop a debate once the round after N starts
  and end a round that holds 12 turns, since nothing else ends them.
  Backend suite per file: all pass.
- T3: frontend End round button (`Terminar ronda`, enabled while running
  or paused, `end_round` command with `expected_status`), `rounds` and
  `max_interventions_per_round` removed from types, fixtures and the setup
  form; the status bar shows the current round only. RED: controls,
  ModeratorControls, socket and setup tests failed first. vitest 378
  passed. `DebateContainer.tsx` was NOT touched (pre-existing WIP): it
  still needs `endRound` from `useDebateSocket`, `onEndRound={endRound}`
  on `ModeratorControls` and the `totalRounds` prop removed (tsc fails
  only there until applied; verified green on a scratch copy).
- T4: docs (architecture.md, README, WS docstring) updated alongside T1-T2.
  Checks: `pytest -q tests` 1422 passed, 2 skipped; `ruff check`, `ruff
  format --check`, `mypy` clean; vitest 378 passed; oxlint clean; `tsc -b`
  fails only in `DebateContainer.tsx` (pending wiring above).
- T5 (route: delegated direct): a paused `end_round` now completes the
  round and launches an internal `close_round` run that calls
  `_resume_point` (same fact-check stage, events, budget refusal and
  failure -> `awaiting_verification` as a normal verification) and then
  settles `paused` with reason `moderator_ended` (quiet, no `error`
  event) without starting the next round. `resume` finds the round
  completed and verified and starts the next one directly with the
  current topic (a `change_topic` in between applies). Decision: the
  running branch keeps starting the next round by itself. Also: `stop`
  on a run that is already recording its outcome now waits for it and
  then stops what it left waiting (cancelling mid-settle could leave
  the status `running`; found as a flaky hang in the WS test). Frontend:
  `moderator_ended` label ("Ronda cerrada y verificada. Fija la siguiente
  pregunta ... Reanudar") in the status bar; no UI redesign. RED:
  `tests/orchestration/test_end_round_verification.py` (5 tests) failed
  first. GREEN: `pytest -q tests` 1427 passed, 2 skipped; ruff check,
  ruff format --check, mypy clean; vitest 379 passed; oxlint clean;
  `tsc -b` clean. Commit: see git log (`feat(debate): verify the round at
  once when the moderator ends it while paused`).
