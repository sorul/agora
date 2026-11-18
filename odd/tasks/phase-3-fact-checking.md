# Phase 3 — Evidence-based fact-checking

## Objective

Add an independent, politically neutral fact-checker that runs after every
completed debate round, extracts relevant claims, assesses them only
against the local RAG corpus, persists traceable verdicts, shows them to
the moderator and feeds them to participants in the next round. Phase 4
is out of scope.

## Problem / why

Phase 2 validates *citations* (a marker points to a passage retrieved for
that turn) but nothing checks whether a claim is actually supported by the
corpus. Real parties (Phase 2.1) make misattribution a concrete risk.

## Scope (authorized: Phase 3 only)

Claim extraction, verdicts, evidence-based verification, political
attribution rules, LangGraph fact-check stage, feedback to agents, cost
guard + cache, SQLite migration 8, REST/WS exposure, Spanish frontend
panel, tests, docs.

## Constraints

- Preserve architecture (feature-first; domain/ports free of adapters;
  `agora.llm.factory` builds LLM clients; `agora.knowledge.policy` builds
  retrievers), REST/WS envelopes, streaming, Phase 2/2.1 behavior.
- Schema only via new migrations (latest is 7 → this phase adds 8).
- All LLM calls via `MeteredLLMClient` (no bypass of `BudgetGuard`).
- `web_search_enabled = False`; local corpus only.
- No paid LLM calls; FakeLLM + deterministic fixtures. Never modify
  `references/`. Python: 2 spaces, single quotes, 80 cols, typed.
- Branch `feat/phase-3-fact-checking` from `main` (0c303d6). Delivery
  strategy `single-pr` (same as previous phases). RDD off (global).
- The uncommitted `.env.example` change belongs to the user; never stage it.

## Design decisions

- **Domain** (`agora.verification`): replace the unused
  `ClaimStatus(VERIFIED/REFUTED/UNVERIFIABLE)` with
  `VerificationStatus = supported | contradicted | insufficient_evidence |
  not_verifiable` and add `ClaimKind = factual | party_position |
  prediction | opinion | rhetorical`. `EvidenceStatus` (citation
  validation) stays untouched and is kept visually/semantically separate.
- **Claim** keeps `intervention_id`, exact `quote` (must be a substring of
  the intervention content, else dropped), normalized `text`, `kind`,
  `speaker_id`/`party_id` and an optional `target_party_id` for
  party-position claims.
- **Pipeline per round** (`FactChecker` service, port-based):
  1. One batched extraction call for all interventions in the round
     (skipped entirely if the round has no interventions). Output is JSON,
     schema-validated with pydantic; at most N claims per intervention.
  2. Non-verifiable kinds (prediction/opinion/rhetorical) get
     `not_verifiable` deterministically — no verification call.
  3. Retrieval per verifiable claim via `RetrievalService` (bounded
     top-k / chars). Party-position claims first query the target party's
     documents, then the general corpus.
  4. Cache lookup by key = sha256(normalized claim text, kind, target
     party, verifier model, prompt version, sorted evidence fingerprints
     `chunk_id@content_hash@embedding_space`). Hits are reused, no call.
  5. One batched verification call for the remaining claims; passages are
     numbered `E1..En` per claim inside the untrusted `<documentos>` block.
  6. Deterministic post-validation: unknown markers dropped; a
     supported/contradicted verdict with no valid evidence → 
     `insufficient_evidence`; party-position supported/contradicted
     requires evidence from a document of the target party, otherwise →
     `insufficient_evidence`; non-verifiable kinds are always
     `not_verifiable`. Model internal knowledge is never evidence.
- **Failures**: invalid JSON / schema / LLM error → the round's
  verification is recorded as `failed` (no invented verdicts) and the
  debate continues. `BudgetExceededError` → round verification `paused`
  and the debate pauses (existing runner path). Cancel → `cancelled`.
- **Round verification status**: `pending | completed | failed | paused |
  cancelled | not_applicable` (simulation mode / fact-check disabled →
  `not_applicable`, never "verified").
- **Graph**: new node `fact_check` after `end_round`, before routing to the
  next round or `finish`; idempotent (skips a round already `completed`).
- **Feedback**: next round prompts get a Spanish section "Verificación
  independiente (basada en el corpus disponible)" with the speaker's own
  non-supported findings first, bounded; inconclusive results are labeled
  as such. Past interventions are never modified.
- **Config**: `AGORA_FACT_CHECK_MODEL` (defaults to `default_model`),
  `DebateConfig.fact_check_enabled` (default true; only documentary mode).
- **Exposure**: WS event `round.verified`; REST detail gains
  `verifications` (per round + findings + evidence passages).

## Tasks

- [x] **T1 Domain + migration 8 + repository** — verification models,
  tables `claims`, `claim_evidence`, `round_verifications`,
  `verification_cache`, SQLite repository + tests. Route: delegated
  (writer trigger: 2+ non-trivial files). Commit `a50464a`.
- [x] **T2 FactChecker service** — prompts (Spanish), JSON parsing,
  extraction, retrieval, cache, verification, deterministic validation,
  attribution rules, FakeLLM fact-check responder + unit tests. Route:
  delegated (writer trigger). Commit `f60cf03`.
- [x] **T3 Graph + runner + feedback + API/WS** — `fact_check` node,
  budget/cancel/failure handling, next-round feedback, config/model
  setting, REST DTOs, WS event, e2e FakeLLM tests. Route: delegated
  (writer trigger: 2+ non-trivial files). Commits `ed2150a`
  (orchestration), `29fda95` (api).
- [x] **T4 Frontend** — protocol/reducer/types, verification panel per
  round with expandable evidence, labels, Vitest. Route: delegated
  (writer trigger: 2+ non-trivial files). Commit `d6d1f3b`.
- [x] **T5 Docs + close** — architecture.md (phase table, module map,
  LLM cost, orchestration outcomes, recovery, migration 8, new
  "Fact-checking" section, REST/WS, settings, factual integrity,
  frontend panel, limitations, deferred), this document. Route: delegated
  (one bounded docs writer; reading to prepare the write). Commit:
  `docs: document phase 3 fact-checking` (hash in the follow-up
  `docs: record phase 3 close evidence` commit, see Progress).

## Acceptance criteria

See the Phase 3 definition of done (16.1–16.14 of the brief).

## Checks

Backend: `poetry run pytest -q`, `poetry run ruff check .`,
`poetry run ruff format --check .`, `poetry run mypy`.
Frontend: `npm test`, `npm run typecheck`, `npm run lint`, `npm run build`.

## T1/T2 implementation choices

- `EvidenceRef` carries no `claim_id` (the verdict owns it); verdict
  columns live in `claims` (NULL while unverified). `ClaimVerdict`
  enforces: `supported` needs a `supports` ref, `contradicted` a
  `contradicts` ref, `not_verifiable` has no evidence.
- `save_round` replaces a round's claims atomically (idempotent);
  `upsert_round` stores status only. Old `test_claim_status_values`
  (tests/domain) was rewritten for the new enums.
- `FactChecker.verify_round` persists: `completed` rounds are returned
  from storage without calls; failures record `failed` and raise
  `VerificationFailedError`; budget refusals record `paused` and
  re-raise. Other unexpected errors leave the row `pending`.
- Omitted verdicts: a claim the verifier left out keeps no verdict;
  the round fails only when none of the requested verdicts came back.
- Deterministic, call-free verdicts: no passages, or a party position
  with no passage of the target party → `insufficient_evidence`.
  Conflicting supports+contradicts → `insufficient_evidence`, high
  uncertainty. Party positions with an unknown target are dropped.
- Cache: only verifier outcomes; skipped when a passage's document
  metadata (hash/space) is unknown; markers are remapped by chunk on hit.
- `neutralize_passage` moved to `agora.knowledge.untrusted` (same
  behavior for debate prompts; the fact-checker also neutralizes `[E…]`).
- Setting `AGORA_FACT_CHECK_MODEL` → `Settings.fact_check_model`,
  `Settings.resolved_fact_check_model` falls back to `default_model`.
- T2 test-first deviation: service written before its tests (RED not
  observed for T2; T1 RED observed).

## T3 implementation choices

- Graph: `end_round → fact_check → (select_speaker | finish)`; the node
  begins the next round, so `round.verified` comes before the next
  `round.started` and before the final `debate.status`.
  `recursion_limit` = `rounds * (2m + 5) + 10`.
- `orchestration/fact_check.RoundFactCheckStage` (built by the runner
  with the metered LLM, `resolved_fact_check_model`, the runner's
  retrieval provider, verification/document/cost repos on the debate
  connection). It skips rounds already `completed`/`failed`/
  `cancelled`/`not_applicable` (no call, no event). It publishes
  `round.verified` after persisting, also for `paused` and `cancelled`.
  Non-service errors → `failed` with `external_source_disabled` or
  `internal_error`. `cost_eur` = sum of ledger rows (agent
  `fact_checker`, purposes `claim_extraction`/`fact_check`, that round);
  `not_applicable` rounds keep `cost_eur = null`, `model = null`.
- One serializer `verification/report.round_report` feeds the event and
  the REST DTO (`RoundVerificationOut`), so both are identical.
- Feedback: only the previous round's `completed` findings; own
  `contradicted` then `insufficient_evidence`, then others'
  `contradicted`; ≤ 6 items, quote ≤ 200 / explanation ≤ 240 chars,
  neutralized (tags, `[F..]`/`[E..]`, guillemets), single line. The
  rules (and the replacement of "no independent verification" in the
  documentary prompt) appear only when the section is present, so
  prompts without findings are unchanged. Only documentary turns load
  findings.
- Recovery: pending round verifications of crashed debates → `failed`,
  error `interrupted`, in the same transaction.
- Fake responder prefixes «Rectifico: …» when the prompt has a
  `- Tu afirmación — Contradicha:` line (never happens with the fake
  fact-checker, so existing outputs are unchanged).
- Test-first deviation: implementation written before the new tests;
  RED confirmed by mutation (stage disabled → all 10 stage tests fail).
- Size: ~1500 authored lines (≈ 60 % tests); one coherent behavior,
  delivery strategy remains `single-pr`.

## T4 implementation choices

- Types mirror `verification/report.round_report`; `round.verified`
  added to the union and `SERVER_EVENT_TYPES`. The reducer keeps
  `verifications` sorted by round, loads them from the snapshot
  (`?? []` for older payloads) and upserts by `round_number`; replays and
  older events are dropped by the existing `seq` cursor.
- `verificationViews` resolves parties (claim party, else speaker;
  target party; evidence party) to name/handle/color; the normalized text
  is shown only when it differs from the quote.
- `RoundVerificationPanel` («Verificación independiente · Ronda N») goes
  after the round's interventions in `InterventionList`; findings link to
  `#intervention-<id>` (cards now carry that id). Evidence opens with a
  button (`aria-expanded`/`aria-controls`). No per-party aggregates.
  Verdict/status colors are fixed non-party colors plus text and border
  style. Failure codes map to Spanish reasons (`code[: detail]`), unknown
  ones show `Motivo: …`; `not_applicable` reads «No aplica en modo
  simulación» (or «verificación desactivada» in documentary mode).
- The citation badge now reads «Validación de citas: …» (label text kept,
  existing tests unchanged).
- Setup form: «Verificación de hechos» checkbox only in documentary mode
  (defaults from `fact_check_enabled`); `fact_check_enabled` is sent only
  for documentary debates. `SimulationNotice` gets `factCheck` and no
  longer says «no independent verification» when it is on.
- Test-first: reducer RED observed (5 failing) before implementation;
  the panel tests were written before the component.

## Progress

- Branch created; exploration done.
- T1 done (`a50464a`), T2 done (`f60cf03`). Checks: pytest 532 passed /
  2 skipped; ruff check, ruff format --check, mypy clean.
- T3 done (`ed2150a`, `29fda95`). Checks: pytest 556 passed / 2 skipped;
  ruff check, ruff format --check, mypy clean.

- T4 done (`d6d1f3b`). Checks: `npm test` 186 passed (13 files);
  typecheck, lint (oxlint), build clean.
- T5 done: `docs/architecture.md` documents Phase 3; full checks below.
  Phase 3 COMPLETE on `feat/phase-3-fact-checking` (not pushed, not
  merged; delivery `single-pr`).

### Phase 3 commits (`git log --oneline main..HEAD`)

| Commit | Message |
|--------|---------|
| `a50464a` | feat(verification): add claim verdict models and storage |
| `f60cf03` | feat(verification): add evidence-based fact checker service |
| `503e792` | docs: track phase 3 fact-checking tasks |
| `ed2150a` | feat(orchestration): verify each round with the fact checker |
| `29fda95` | feat(api): expose round verifications |
| `7593355` | docs: record phase 3 round verification progress |
| `d6d1f3b` | feat(frontend): display round fact-check results |
| `4702004` | docs: record phase 3 frontend task evidence |
| T5 | docs: document phase 3 fact-checking (+ close-evidence follow-up) |

## Verification evidence (T5, full checks)

| Command | Result |
|---------|--------|
| `poetry run pytest -q` | 556 passed, 2 skipped |
| `poetry run ruff check .` | All checks passed |
| `poetry run ruff format --check .` | 183 files already formatted |
| `poetry run mypy` | Success: no issues found in 174 source files |
| `npm test` (frontend) | 186 passed (13 files) |
| `npm run typecheck` | `tsc -b` exit 0 |
| `npm run lint` | oxlint exit 0, no findings |
| `npm run build` | built (JS 256.10 kB, CSS 7.63 kB) |

## Definition of done (evidence)

The brief's exact 16.1–16.14 wording is not stored in the repository;
the mapping below follows the Phase 3 scope and should be read against
the brief.

| # | Area | Evidence |
|---|------|----------|
| 1 | Claim kinds and verdicts (domain) | `verification/models.py`; `tests/domain/test_supporting_models.py` (`a50464a`) |
| 2 | Migration 8 + repository | `persistence/sqlite/migrations.py`; `tests/persistence/test_verification_repository.py`, `test_migrations.py` (`a50464a`) |
| 3 | Batched claim extraction, exact quotes, limits | `verification/service.py`; `tests/verification/test_fact_checker.py` (`f60cf03`) |
| 4 | Deterministic `not_verifiable` | `tests/verification/test_fact_checker.py` (`f60cf03`) |
| 5 | Local retrieval only; web search refused | `tests/verification/test_fact_checker.py`, `test_fake_stack.py` (`f60cf03`) |
| 6 | Cache (prompt version + evidence fingerprints) | `tests/verification/test_fact_checker.py` (`f60cf03`) |
| 7 | Deterministic post-validation + attribution rules | `tests/verification/test_fact_checker.py` (`f60cf03`) |
| 8 | Prompt-injection neutralization, neutral prompts | `verification/prompts.py`, `knowledge/untrusted.py`; `tests/verification/test_fact_checker.py` (`f60cf03`) |
| 9 | Failures recorded, never invented verdicts | `tests/verification/test_fact_checker.py`, `tests/orchestration/test_round_fact_check.py` (`f60cf03`, `ed2150a`) |
| 10 | Graph stage, budget pause, cancel, idempotency, recovery | `orchestration/fact_check.py`, `graph.py`, `recovery_repository.py`; `tests/orchestration/test_round_fact_check.py`, `test_recovery.py` (`ed2150a`) |
| 11 | Feedback to next round | `orchestration/prompts.py`; `tests/orchestration/test_prompts.py`, `tests/llm/test_fake_responder.py` (`ed2150a`) |
| 12 | REST `verifications` + WS `round.verified` | `api/schemas.py`, `api/queries.py`, `verification/report.py`; `tests/api/test_round_verifications.py` (`29fda95`) |
| 13 | Spanish frontend panel, toggle, labels | `RoundVerificationPanel.tsx`, `debateReducer.ts`, `labels.ts`, `views.ts`; `RoundVerificationPanel.test.tsx`, `debateReducer.test.ts`, `DebateContainer.test.tsx`, `DebateSetupContainer.test.tsx` (`d6d1f3b`) |
| 14 | FakeLLM only, docs, all checks green | `llm/fake_fact_check.py`, `tests/llm/test_fake_fact_check.py`; `docs/architecture.md`; checks above (T5) |

## Known limitations

- Feedback only from the immediately previous round.
- The deterministic FakeLLM verifier never returns `contradicted`
  (covered with scripted responses in tests).
- Cache skipped when a passage's document hash or embedding space is
  unknown.
- No document dates/versions beyond ingested/updated times and
  `content_hash`: "outdated" handling relies on the model reading dates
  in passages.
- Quotes must match the intervention exactly.
- Verifier quality is bounded by the retrieval threshold and per-claim
  top-k/character limits.
- Party attribution depends on explicit `party_id` upload metadata.

## Next step

Phase 3 is complete. Phase 4 requires explicit authorization. Push, PR
and merge remain the user's decisions.
