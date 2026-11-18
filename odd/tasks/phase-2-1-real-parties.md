# Phase 2.1 — Real political parties and visual identity

## Objective

Replace the fictional production catalog with seven configurable real
Spanish parties, one spokesperson each named after its party, with
application-defined colors stored as party metadata and applied
consistently and accessibly in the UI. Phase 3 is out of scope.

## Problem / why

Phase 1–2 shipped only fictional parties with fictional personal names.
Real parties raise a political-accuracy risk: the system must never
invent party positions; official positions come only from local
documents with explicit party metadata.

## Scope (authorized: Phase 2.1 only)

Party catalog + colors + migration, spokesperson identity, prompt rules
for political accuracy, mentions with real handles, FakeLLM compatibility,
frontend colors/badges/mentions/accessibility, tests, docs.

## Constraints

- Preserve architecture, REST/WS envelopes, streaming, persistence,
  citations, budget controls; schema changes only via new migrations
  (latest is 6). Historical debates (fictional parties) stay readable.
- Coordinator stays deterministic and ideology-free.
- No paid LLM calls; no network in tests. Do not modify `references/`.
- Branch `feat/phase-2-1-real-parties` stacked on `feat/phase-2-local-rag`
  (d5c78a0, not merged). Delivery `single-pr`. RDD off.
- The uncommitted `.env.example` change belongs to the user; never stage it.

## Design decisions

- **Catalog**: packaged `real_parties.json` with the seven parties
  (`psoe` PSOE #E30613, `pp` PP #0056A6, `podemos` Podemos #6E2C91,
  `frente_amplio` Frente Amplio #E75480, `vox` Vox #63BE21, `salf` SALF
  #795548, `democracia21` Democracia 21 #F4C430). Colors are
  application-defined, not official branding (stated in the fixture
  notice and docs). Extensible: adding a party = adding a JSON entry.
  ~~`AGORA_PERSONA_CATALOG` (`real` default | `fictional`) selects what is
  seeded and listed; the fictional fixture stays for tests only.~~
  Superseded by T5: a single real catalog, no setting, no fictional
  fixture; legacy rows stay stored for history.
- **Party model**: adds `color` (validated `#RRGGBB`) persisted in a new
  `parties.color` column (migration 7, nullable for legacy rows → neutral
  fallback in the API). Mention handle (`acronym`) widened to
  `^[A-Z][A-Z0-9]{1,9}$`: PSOE, PP, PODEMOS, FA, VOX, SALF, D21. The
  real parties carry no ideological description (empty/neutral) so the
  system never invents positions.
- **Catalog listing**: `/api/parties` lists only parties of the active
  catalog (`is_fictional` matches). Parties already in SQLite from older
  catalogs are never deleted, so historical debates still load their
  participants.
- **Spokesperson**: separate id (`portavoz-<party_id>`), `display_name`
  equal to the party display name, stable distinct non-ideological
  communication style per party (structure/tone only), optional `model`
  override kept.
- **Political accuracy (prompts)**: spokesperson is a simulated
  spokesperson, never a real politician or official representative.
  Documentary mode: a party's position may be stated only with a citation
  to a document associated with that party; other parties' documents may
  be cited; missing documentation must be acknowledged explicitly;
  absence of evidence ≠ having no position; hypothetical arguments must
  be labelled (`[hipotético]`) and kept apart from documented positions.
  Simulation mode: no documented positions exist, so every policy stance
  is framed as a hypothetical argument and never asserted as the party's
  official position.
- **Document associations**: only the explicit `party_id` upload field
  associates a document to a party; filenames are never used.
  Passages in the prompt show their party (or "sin partido").
- **FakeLLM**: interventions stay clearly simulated, phrased as
  hypothetical arguments, no "nuestro programa propone" style official
  claims, keeps citation behavior.
- **Frontend**: party color from API metadata (no hardcoded colors),
  text color computed from luminance (WCAG contrast ≥ 4.5:1), color always
  paired with the party name/handle text; applied to selector, card
  headers, badges and mentions. Spokesperson personal name not shown when
  equal to the party name.

## Tasks

- [x] **T1 Catalog, colors, migration 7, identity** — model, fixture,
  seed, repository, settings, API party schema, mentions pattern, test
  fixture migration. Route: delegated (writer trigger).
- [x] **T2 Political-accuracy prompts + FakeLLM** — prompt rules for both
  modes, FakeLLM hypothetical phrasing, document association tests.
  Route: delegated (same writer as T1).
- [x] **T3 Frontend identity** — colors, contrast, badges, mentions,
  selector, card header. Route: delegated.
- [x] **T4 E2E + docs** — documentary FakeLLM debate with real parties,
  historical compatibility e2e, README/architecture. Route: delegated
  (with T3 writer or separate).

- [x] **T5 Single real catalog (user request 2026-11-18)** — remove the
  fictional catalog option: delete `AGORA_PERSONA_CATALOG`, the packaged
  `fictional_parties.json` and its loaders; production and tests use the
  real catalog only. Legacy party rows already in SQLite are never deleted
  so historical debates stay readable (tested by inserting a legacy row
  directly). Supersedes the `AGORA_PERSONA_CATALOG` design decision.
  Route: delegated (writer trigger: many test files).

## Acceptance criteria

Definition of done 1–9 of the Phase 2.1 brief; all existing tests plus
new ones pass; ruff, format, mypy, vitest, tsc, oxlint clean.

## Checks

`poetry run pytest -q`, `poetry run ruff check .`, `poetry run ruff
format --check .`, `poetry run mypy`, `cd frontend && npx vitest run &&
npx tsc -b && npx oxlint`.

## Progress

- Baseline: branch from d5c78a0 (Phase 2: 431 pytest passed / 2 skipped,
  120 vitest).

- T1 done: `real_parties.json` (7 parties, ordered, colors, form-only
  spokesperson styles), catalog validation (unique ids/handles/
  spokesperson ids, colors required), migration 7 (`parties.color`,
  `parties.catalog_order`), `AGORA_PERSONA_CATALOG`, `/api/parties`
  filtered to the active catalog in catalog order with `color` (neutral
  `#6B7280` fallback), new debates and document uploads reject parties
  outside the active catalog (422), widened handles and mention regex.
  Legacy API suite pinned to `persona_catalog='fictional'`; new
  `real_client` tests. Checks: pytest 469 passed / 2 skipped, ruff
  check clean, ruff format clean, mypy clean.

- T1 commit: fbac05b.
- T2 done: both prompt modes frame a simulated spokesperson (never a
  real politician or official representative) and forbid inventing
  party positions; simulation mode labels every stance `[hipotético]`;
  documentary mode allows party positions only with own-party passages,
  requires «No consta documentación de <partido> sobre este punto» (also
  injected per turn when no passage is from the speaker's party), keeps
  absence of evidence ≠ no position and separates `[hipotético]`
  arguments. FakeLLM bodies are hypothetical (`[hipotético]`, no official
  claims), widened mention regex, flags missing own-party documents.
  Document association tests (filename never infers a party). Checks:
  pytest 479 passed / 2 skipped, ruff check clean, ruff format clean,
  mypy clean.
- T1b (inline, found while verifying historical compatibility; T2 =
  c701720): a cancel landing after the finish node persisted FINISHED
  (e.g. shutdown while the status event is published) rewrote the debate
  as `stopped`. Runner now re-raises without settling when the context is
  already FINISHED. RED observed (`STOPPED is FINISHED` assertion) in
  `test_shutdown_after_finish_keeps_the_debate_finished`, then GREEN.
  Checks: pytest 480 passed / 2 skipped, ruff, format, mypy clean.

- T3 done (dc93be3): `src/ui/partyColor.ts` (validation, `#6B7280`
  fallback, WCAG luminance/contrast, black/white text, CSS custom
  properties) and `src/ui/richText.ts` (participant `@HANDLE` mentions
  mirroring the backend regex, `[sin verificar]`, `[hipotético]`);
  `PartyBadge`; selector with swatch, name, `@HANDLE`, «Turno N»;
  card with party heading, handle badge, accent border, fictional
  spokesperson muted, colored mentions; participant badges in the
  status bar; party badge in the document list; swatch next to the
  upload select. Simulation notice no longer says "partidos ficticios"
  (now: simulated spokespeople, hypothetical stances). Contrast:
  PSOE 4.88 (white), PP 7.29 (white), Podemos 8.63 (white), FA 5.98
  (black), Vox 8.92 (black), SALF 6.55 (white), D21 12.79 (black),
  fallback 4.83 (white). RED observed for the utility tests (modules
  missing), then GREEN; component tests written with the components.
  Checks: vitest 158 passed, tsc clean, oxlint clean, vite build ok,
  pytest 480 passed / 2 skipped, ruff, format, mypy clean.
- T4 done: `tests/api/test_real_party_debates.py` (df98e9d) —
  documentary debate PSOE/Vox/Democracia 21 with one program each for
  PSOE and Vox plus a reference doc, characterization tests (behavior
  already implemented, no RED). Docs: README party catalog section,
  architecture personas catalog, migration 7, handles, political
  accuracy, UI identity. Suggested `.env.example` line (user-owned
  file, not edited): `AGORA_PERSONA_CATALOG=real`. Checks: pytest 482
  passed / 2 skipped, ruff, format, mypy clean; vitest 158 passed, tsc,
  oxlint clean, vite build ok.

- T5 done (user request: one mode, the real one): removed
  `Settings.persona_catalog`, `PersonaCatalog`, `Party.in_catalog`,
  `load_real_personas`/`load_fictional_personas`/`seed_fictional_personas`
  and `fictional_parties.json`. API: `load_personas()`,
  `seed_personas(repo)`, `active_party_ids()` (catalog ids in order;
  `parse_catalog` validation kept). `/api/parties` lists exactly the
  catalog parties; debates/documents reject stored legacy parties with
  `Partido no disponible: <id>` and unknown ones with `Partido
  desconocido: <id>` (422). `is_fictional` kept (column, field, API) to
  read legacy rows; the frontend uses it via fixtures/types. Whole suite
  migrated to the real catalog; `real_client`/`real_settings` merged
  into `client`/`settings`; historical compatibility now inserts a
  legacy party + spokesperson and a debate directly in SQLite. Removed
  tests: the fictional fixture content test (fixture deleted; replaced
  by an active-party-ids test) and the catalog setting test (setting
  removed). No new migration. Checks: pytest 481 passed / 2 skipped,
  ruff check clean, ruff format clean, mypy clean; vitest 158 passed,
  tsc clean, oxlint clean. Commit hashes: T3 dc93be3, T4 df98e9d +
  12eb369, T5 recorded in git log (`refactor(personas): keep a single
  real party catalog`).

## Definition of done (Phase 2.1 brief)

1. [x] Seven parties in the interface —
   `test_parties_list_the_real_catalog_in_order`; vitest «lists the
   seven parties in catalog order with their handles».
2. [x] Each party has an assigned color — same API test (colors);
   `partyColor.test.ts` «%s text reaches at least 4.5:1 on its color»;
   vitest «shows the party name and a handle badge in the party color»,
   «shows the party of a document as a badge».
3. [x] Public spokesperson names match party names —
   `test_parties_list_the_real_catalog_in_order`,
   `test_documentary_real_party_debate_end_to_end` (started
   `display_name`); vitest «hides the spokesperson name when it equals
   the party name».
4. [x] Participant count configurable —
   `test_any_subset_of_real_parties_creates_a_debate`,
   `test_debate_needs_two_active_catalog_parties`; vitest «selects any
   subset and shows the speaking turn as text».
5. [x] Dynamic interpellations working —
   `test_documentary_real_party_debate_end_to_end` (`addressed_to`),
   `test_real_handles_route_replies_within_the_debate`,
   `test_similar_real_handles_do_not_collide`; vitest «renders
   participant mentions only as colored badges», `richText.test.ts`.
6. [x] Documentary citations functional —
   `test_documentary_real_party_debate_end_to_end` (chunks resolve,
   restart), `test_citations_survive_a_restart`.
7. [x] Existing debates accessible —
   `test_historical_fictional_debates_survive_the_real_catalog`,
   `test_shutdown_after_finish_keeps_the_debate_finished`; vitest «keeps
   a fictional spokesperson of a historical debate, muted».
8. [x] FakeLLM debates without API credentials —
   `test_real_debate_runs_with_the_fake_llm`,
   `test_simulation_real_party_debate_is_hypothetical`,
   `test_documentary_real_party_debate_end_to_end`.
9. [x] Backend and frontend tests pass — pytest 482 passed / 2 skipped;
   vitest 158 passed; ruff, format, mypy, tsc, oxlint clean.

## Next step

Stop: Phase 2.1 complete; Phase 3 requires explicit authorization.
