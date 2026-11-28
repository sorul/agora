# Phase 6 — History, analytics, optional web search and release readiness

Objective: final planned phase (brief: `odd/tasks/phase-6-brief.md`,
verbatim). Branch `feat/phase-6-history-analytics-web-search` from `main`
(6f42275). Delivery `single-pr`. Runners: `poetry run pytest`, Vitest.

## Specs

User decisions (2026-11-25) override the brief where they conflict:

- **D1** Brief §9 "Number of rounds" / "Maximum interventions per
  round": "Nole hagamos caso." Rounds and turn limits stay removed
  (moderator `end_round`, commit 06f1554).
- **D2** "Un debate termina cuando se pulsa el boton de detener debate."
  A debate is completed when it is `stopped` by the moderator; analytics
  "completed debates" and exports of "completed or stopped" debates use
  `stopped` (and legacy `finished`).
- **D3** "pongamos un titulo que sea la fecha por defecto, y con
  posibilidad de renombrarlo". New `title`, default = creation date.
- **D4** "no creemos campo duracion". Duration is derived from persisted
  timestamps (rounds), never stored.
- **D5** Web search switches (assistant proposal, user: "Correcto"): a
  global `.env` provider configuration enables the capability (no
  provider = no adapter, no code path to the web); the per-debate
  `DebateConfig.web_search_enabled` decides use, only accepted when the
  global capability is ready (`422` otherwise). Both default `False`.
- **D6** `pause_after_each_intervention` joins the §9 per-debate settings;
  e2e scenarios resume after each automatic pause.
- **D7** "Yo quitaria el "smulation mode" para siempre" / "la base de
  datos actual me da igual, como si se borran todos. El modo simulacion
  no sirve para nada." Simulation mode is removed everywhere (code,
  prompts, API, UI, tests, docs); every debate is documentary and needs
  indexed documents. No compatibility with stored simulation debates.
  Brief §14 / §16.15 historical compatibility = migrations work on a new
  database and on the current schema (no legacy simulation configs).

Brief requirements (section numbers of `odd/tasks/phase-6-brief.md`;
read the section verbatim, apply D1–D7):

- **S1** §3 Debate history: listing (search title/topic, filters by
  parties, creation date, status; sort by date, duration, cost; bounded
  pagination; entry fields minus "Documentary or simulation mode" per
  D7), read-only historical detail without LLM requests and never
  resuming, rename, delete with explicit confirmation (never running
  debates; shared documents/parties/other debates intact), duplicate
  configuration only.
- **S2** §4 Export: Markdown (Spanish headings) and JSON (English
  identifiers) of stopped debates, all listed contents, chronological,
  simulated-statement disclaimer, source traceability that survives
  document deletion, no secrets, no LLM calls.
- **S3** §5 Analytics: global, per-debate, retrieval and coordination
  metrics from persisted records; estimates vs provider-reported; no
  double counting; no LLM cost.
- **S4** §6 Optional web search: source policy enforced in service and
  adapter layers; provider-independent port; fake provider for tests;
  provider evaluation and recommendation (no paid dependency, no real
  searches without authorization); selective search strategy and
  per-debate / per-intervention limits, dedup; external evidence
  metadata and classification; security (prompt injection, URL
  validation, SSRF, size limits, no credentials, no downloads, minimal
  data to providers); separate persistence, never auto-added to the RAG
  index.
- **S5** §7 Web search in fact-checking without weakening current rules.
- **S6** §8 Search cost management inside the existing budget.
- **S7** §9 Advanced configuration: per-debate settings (minus D1, plus
  D6, minus simulation per D7) and application-level non-sensitive
  defaults with server validation, Spanish labels, restart markers, no
  secrets, no `.env` writes, no second conflicting configuration system.
- **S8** §10 Observability: emit `moderator_command` and `topic_changed`
  at durable boundaries without retry duplicates; Spanish diagnostic
  labels; diagnostic export; review the Phase 5 known limitations.
- **S9** §11 Reliability review: fix reproducible defects only.
- **S10** §12 Frontend usability and navigation (new / active /
  history / documents / analytics / configuration).
- **S11** §13 Documentation and `.env.example` additions (reported, not
  written).
- **S12** §14 Tests and the nine FakeLLM end-to-end scenarios.
- **S13** §16 definition of done and §17 final report.

## Tasks

Route evidence: the phase spans ~6–9k authored lines over ~12 units in
most backend and frontend modules; writing them inline cannot fit one
parent context, so each unit goes to one bounded sequential writer
(context backstop). Provider research runs read-only in parallel.

- [x] **T1** Remove simulation mode (D7). S7, S12. Route: delegated.
  `grounding_mode` gone from config/API/UI (`422 extra_forbidden` if
  sent; stored key ignored); creation always needs an indexed document;
  fact-check follows only `fact_check_enabled`; `SimulationNotice` →
  `DebateNotice` (AI-simulated spokespersons disclaimer kept). RED 9
  backend tests → GREEN; backend 1419 passed / 2 skipped, frontend 376,
  ruff/format/mypy/typecheck/lint/build clean. Risk: item 3 requested
  (both consumers updated), no verifier.
- [x] **T2** Debate title, history listing, rename, delete, duplicate
  (backend). S1. Route: delegated (parallel with T4). Migration 24
  `debates.title`; `GET /api/debates` (q, party_id AND, status, dates,
  sort created_at|duration|cost, limit ≤100); `PATCH` title; `DELETE
  ?confirm=true` (409 unless created/stopped/finished/failed; cascades,
  forgets checkpoint); `POST /{id}/duplicate`. 35 new tests GREEN
  (RED only at collection); backend 1461 passed. Risk: item 1 (delete,
  schema) → independent verifier: S1 PASS, no blockers (cascade,
  FK pragma, other rows byte-identical, migration 24 fresh and from 23).
- [x] **T2b** (commit `93f38d3`; migration 25 citation snapshot
  columns; runner delete marker; backend 1486 passed; Risk: items 1, 4
  → verifier) Verifier advisories: delete/start race (WS `runner.start`
  outside the delete guard), `forget()` failure after commit returns
  500, stale migration comment, date filters in UTC vs local titles,
  listing does not default an empty title; add the verifier probes
  (`/tmp/tmp.hQsLRvGSDJ/ws/tests/api/test_probe_t2.py`) as regression
  tests. S1. Route: delegated after T3 (shared `routes/debates.py`).
- [x] **T3** Historical detail and Markdown/JSON export (backend). S1,
  S2. Route: delegated. Detail: existing REST already covers every
  brief item (pinned by a zero-LLM-call test). `GET /api/debates/{id}/
  export?format=markdown|json` (409 unless stopped/finished/failed;
  `schema_version: 1`; costs = analytics; deleted documents marked
  `available: false`). RED 9 → GREEN 10. Gap: citations do not snapshot
  `source_title`/`effective_date` (→ T2b). Risk: item 3 additive and
  requested, no verifier.
- [x] **T4** Analytics (backend). S3. Route: delegated (parallel with
  T2, disjoint surfaces). Commit `5de1f77`. `GET /api/analytics`,
  `GET /api/debates/{id}/analytics`; unavailable: provider-billed cost,
  failed vs cancelled split (ledger status `incomplete`). Search costs
  appear under `by_role` if T7 records purpose `search`. RED 7 → GREEN.
  Docs snippet pending in `odd/tasks/phase-6-pending-docs.md`. Risk: none.
- [x] **T5** Observability: trace events, diagnostic export, known
  limitations review (backend). S8. Route: delegated (resumed twice
  after rate-limit cuts). `moderator_command` (all 10 types, replay
  adds none) and `topic_changed` via background per-debate
  `trace_later`; `GET /api/debates/{id}/diagnostics/export`; reason
  catalogue `phase-6-reason-codes.md`; fixed: failed retrievals counted
  as cache lookups. Full suite 1637 passed, but two earlier runs hung
  (not reproduced). Risk: item 4 → verifier: S8 PASS, hang not
  reproduced (3 snapshot + 2 baseline full runs, stress loop).
- [x] **T6** Application-level configuration (backend). S7. Route:
  delegated (parallel with T5). Migration 26 `app_settings`; registry
  of non-sensitive Settings/DebateConfig fields (bounds reused, secret
  names refused); precedence env > override > default (parent
  decision); application entries restart-only, debate defaults live;
  `GET/PATCH /api/settings`, `DELETE /api/settings/{key}`;
  `DebateConfigIn/Out` gain `memory_summary_enabled` (parent fixed the
  output + two exact-dict tests). 27 tests RED → GREEN. Risk: none
  (additive table and optional field; no existing data changed), no
  verifier.
- [x] **T7** Web search core: port, fake provider, policy, URL/SSRF
  guard, sanitization, persistence, budget. S4, S6. Route: delegated
  (parallel with T5; resumed after a rate-limit cut). `agora.search`
  (port, disabled + fake providers, `ExternalSearchService`, limits,
  dedup, retries, cancellation, SSRF guard, sanitizer, classifier);
  `AGORA_SEARCH_PROVIDER=none|fake`; `AGORA_WEB_SEARCH_ENABLED`
  obsolete; migration 27 `external_sources` + `external_searches`;
  search costs purpose `search`, analytics `usage` now LLM-only plus
  `search` block and `total_cost_eur`. Parent applied the writer's
  `test_offline_guard.py` patch. Risk: item 2 (SSRF/injection guard),
  items 1/3 → verifier. Follow-ups: Markdown export total must include
  search (T8/T13); fact-checker still refuses web debates (T8).
  Verifier: S6 PASS, S4 FAIL (raw URL could forge the untrusted-data
  end marker). One correction batch `4580a7b` (percent-encoded URLs,
  NAT64/compat/multicast/port 0 refused, bounded sanitizer, look-alikes
  stripped, Markdown total incl. search); parent recheck of the blocker
  PASS (12 probe tests, reproducer encoded).
- [x] **T8** Web search in spokespersons and fact-checker. S4, S5.
  Route: delegated. Speaker searches only with <2 local passages above
  the min score (1 per intervention, query = directed question or
  topic); fact-checker only for factual claims without local evidence
  or with figures/legal keywords; `[Wn]` markers validated per turn;
  local/external conflict → `insufficient_evidence`; `external_only`
  flag; migration 28 (`intervention_external_citations`,
  `claim_external_evidence`); REST/WS/export `external_citations`,
  `external_evidence`, `origin`. Local-only prompts byte-identical
  (golden digests). Full suite 1675 passed before a 2-test schema-list
  fix. Risk: item 2 (untrusted content reaches prompts) → verifier:
  S5 PASS, S4 FAIL (publisher not neutralized, `[F1]` could pose as a
  local citation); parent fixed it inline + added the verifier probes
  (commit below); full suite on f010291 1676 passed (+ known flaky).
  Advisories for T12: Markdown export renders external title/excerpt
  as raw Markdown; no intervention-level external-only marker.
- [x] **T8b** (migration 29 `documents.origin/origin_url/origin_ref`;
  `GET/POST /api/debates/{id}/external-sources[/{source}/promote]` with
  `confirm`; UI external citations, `[Wn]`, origin labels, web search
  indicator, promote dialog, web-origin badge; parent fixed the pinned
  migration count; full suite 1694 passed + 2 flaky in
  `test_moderator_messages_ws.py` (4/4 alone) → T12. Risk: none beyond
  additive columns, no verifier) Frontend for external citations/evidence and the
  `external_only` flag, web search indicator in the debate view, and an
  explicit "promote external source to the local corpus" action (API +
  UI). S4, S10. Route: delegated.
- [x] **T9** Frontend: navigation, history, management, exports. S1,
  S2, S10. Route: delegated. Commit `84fee7a`: six-section nav (active
  debate stays mounted), history filters/sort/pages, rename, confirmed
  delete, duplicate, Markdown/JSON export; fixed: opening a `created`
  debate from the history auto-started it (`autoStart` prop). 26 RED →
  GREEN, 429 frontend tests. Parent added `web_search_available` to
  `GET /api/debates/defaults` (`f562bc8`; test written after the code).
- [x] **T10** Frontend: analytics, configuration, web search toggle,
  Spanish diagnostic labels, diagnostic export. S3, S7, S8, S10. Route:
  delegated (resumed after a rate-limit cut). Commit `a76aa73` (with
  T5's `phase-6-reason-codes.md`, read by the label test). 22 RED →
  GREEN, 454 frontend tests. Open: debate view does not show whether
  web search is on; other `unavailable` reasons stay English.
- [x] **T11** Search provider evaluation (research, read-only). S4.
  Route: delegated (research). Result: `odd/tasks/phase-6-search-
  providers.md` (recommend Perplexity Search API, runner-up Tavily).
  Real provider pending user authorization.
- [x] **T12** Reliability review. S9. Route: delegated (resumed after
  a rate-limit cut). Fixed with RED→GREEN: test trace leak
  (`close_runners`, NO_THREAD_ERRORS), diagnostic export allowlist,
  recovery `moderator_command` events, cancelled-delete orphan,
  `insert_pending` after delete → `debate_not_found`, flaky WS ack
  ordering (`read_until_all`, `ack_for`), Markdown escaping, citation
  markers stripped from fact-check queries. §11 review: no other
  reproducible defect. 4 full runs: 1 hang (not reproduced, 18/18
  under load), 2 single timing flakes. Risk: item 2 (export allowlist)
  → verifier. Inputs: T2b
  verifier (S1/S2 PASS) probes in scratchpad `test_probe_t2b.py` to add
  as regression tests; notes: cancelled delete after commit skips the
  orphan-checkpoint list; uncaught `DebateNotFoundError` from
  `insert_pending` after a delete (pre-existing); known flaky
  `test_moderator_rows_are_acked_announced_and_in_the_snapshot`.
  T5 verifier: five test files (orchestration test_budget_changes,
  test_pause_resume, test_moderation, test_command_durability,
  test_budget_verification) never flush `ModeratorCommandService`
  background traces → closed-loop aiosqlite thread errors (likely cause
  of the intermittent hang); diagnostic export filter is a denylist
  (`claim`, `summary`, `excerpt` pass) → allowlist; startup recovery
  settles commands without a `moderator_command` event; probes in
  scratchpad `test_probe_t5.py`.
- [x] **T13** (e2e `293a323`, docs `5a5d31b`, env lines in
  `phase-6-env-example-additions.md`; T12 verifier blocker — allowlist
  dropped `not_verifiable`/`clarification` — fixed in `c833770` with
  three timing-only test fixes) E2E scenarios, docs, `.env.example` additions, close and
  final report. S11, S12, S13. Route: delegated.

## Log

- **L1** (2026-11-25) User's original request: the Phase 6 brief, kept
  verbatim in `odd/tasks/phase-6-brief.md`, with "si ves alguna
  contradiccion con lo que hemos hecho hasta ahora me dices."
- **L2** (2026-11-25) Contradictions reported (round limits removed,
  `finished` unreachable, no title, no duration, two web search
  switches, auto-pause missing, simulation default). User answers
  recorded as D1–D7; "Correcto, puedes comenzar con el desarrollo."
- **L3** Delivery forecast: ~6–9k authored changed lines; `single-pr`
  as in phases 4–5 (the user merges locally). Checks:
  `poetry run pytest -q tests`, `poetry run ruff check .`,
  `poetry run ruff format --check .`, `poetry run mypy`; in `frontend/`:
  `npm test`, `npm run typecheck`, `npm run lint`, `npm run build`.
- **L4** Baseline on 6f42275: backend 1427 passed, 2 skipped (180 s);
  frontend 379 passed. RDD off (global), so no native review.
- **L5** (2026-11-27) Close. 20 commits `d531205..c833770` on the
  branch (194 files, +24038/−1508 incl. tests and docs). Final checks:
  backend full suite 3× 1728 passed, 2 skipped (no hang); frontend 466
  passed, typecheck, lint and build clean; ruff, ruff format, mypy
  clean. Independent verifiers ran for T2, T2b, T5, T7, T8, T12; every
  blocker was fixed and rechecked. No real LLM or search request was
  made; the real search provider (Perplexity recommended) awaits the
  user's authorization. `.env.example` not edited (user-owned; reading
  it was denied): lines in `phase-6-env-example-additions.md`. Not
  pushed or merged (user's decision).
- **L6** (2026-11-28) User reported «Terminar ronda» "did nothing": the
  round was closed and verified as designed, but the UI showed no
  verification in progress and accepted a second click as a no-op. User:
  "Deberia mantenerse pulsado el boton de terminar ronda y comenzar
  rapidamente en la UI el bloque de verificacion independiente." Fixed in
  `91f0621` (pending verification block on `round.completed`, button
  held pressed while verifying); frontend 472 passed. Branch closed and
  merged into `main` on the user's request ("cierra la rama con un
  commit y mergea con main").
