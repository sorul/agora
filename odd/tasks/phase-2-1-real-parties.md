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
  `AGORA_PERSONA_CATALOG` (`real` default | `fictional`) selects what is
  seeded and listed; the fictional fixture stays for tests only.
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
- [ ] **T3 Frontend identity** — colors, contrast, badges, mentions,
  selector, card header. Route: delegated.
- [ ] **T4 E2E + docs** — documentary FakeLLM debate with real parties,
  historical compatibility e2e, README/architecture. Route: delegated
  (with T3 writer or separate).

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

## Next step

T3.
