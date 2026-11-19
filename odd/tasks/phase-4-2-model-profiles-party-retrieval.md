# Phase 4.2 — Party retrieval quota and model profiles

## Objective

Fix two problems found while testing with a real provider (Gemini):

1. A party never sees its own programme: retrieval has no per-party
   share, so the top passages can all come from another party.
2. Reasoning models spend the output budget on hidden reasoning: speaker
   turns and the fact-checker's JSON get truncated (claim extraction used
   1496 of 1500 tokens → `invalid_output: claim_extraction`). Users must
   never tune tokens or reasoning: they pick a model from a curated
   list, and Agora enforces safe word limits and derives tokens itself.

No Phase 5, no embedding model change (evaluated later with data).

## Evidence (debate bf88f720…, gemini/gemini-flash-latest)

- `retrieval_logs`: all 4 turns (PSOE and PP) retrieved only
  `doc-4f4e0778efeb8808` (psoe.pdf); `pp.pdf` indexed (223 chunks) but
  never in the top (top_k 6, min_score 0.82, E5 scores compressed
  0.76–0.87). `grounding.py:144` "No party filter" (Phase 2 decision).
- `cost_records`: speaker turns of ~300 words used 1218–1481 completion
  tokens; claim extraction 1496/1500 → truncated JSON.

## Decisions (user, 2026-11-19)

- Per-party quota in retrieval (cheapest structural fix).
- Model dropdown per debate from a curated catalog; each model carries
  minimum / maximum / default word limits; the server rejects values
  outside the range (not only the form). Tokens and reasoning effort are
  derived internally from the profile.

## Constraints

- Preserve architecture, REST/WS envelopes (additive), Phase 4/4.1
  behaviour; historical debates readable (config without a model →
  current default).
- All LLM calls via `MeteredLLMClient`; tests use FakeLLM only; no paid
  calls. Python 2 spaces, single quotes, typed, ≤80 cols; UI and
  prompts Spanish; code/docs English. No new dependencies.
- Branch `feat/phase-4-2-model-profiles-party-retrieval` from
  `feat/phase-4-1-moderation-reliability` (51a4cb9: aad6be7 + the
  user's `.env.example` commit). Delivery
  `single-pr`. RDD off (global).
- Uncommitted user-facing tooling (`Makefile`, `scripts/stop-port.sh`,
  README run notes) and `.env*`, `.atl/` are never staged by workers.

## Tasks

- [x] **T1 Per-party retrieval quota** (6d6a836) — reserve a share of `top_k` for
  the speaking party's documents (filtered search), fill the rest with
  the global search, dedupe, keep min score and char budget; calibrate
  against the real local index; setting for the share. Route:
  delegated (one writer).
- [x] **T2 Model catalog + per-debate model (backend)** (6373cdd) — curated
  profiles (id, label, reasoning effort, words min/max/default,
  tokens-per-word, reasoning headroom, fact-check budgets), `GET`
  endpoint, `DebateConfig.model` validated with server-side word
  limits, `max_tokens` and reasoning effort derived from the profile
  and passed through the LLM port. Route: delegated (one writer).
- [x] **T3 Truncation-aware verifier** (bc57203) — detect truncated output
  (finish reason), typed error, one retry with a larger budget.
  Route: delegated (one writer).
- [x] **T4 Frontend** (d83f372) — model dropdown, word field bounded by the
  selected profile, estimated cost. Route: delegated (one writer).
- [x] **T5 Integration, docs, close** (138f1d9, 20e8c3c, 12661a3) — includes T1 verifier minors
  (quota rounding, own-passage char budget, grounding docstring, shared
  test fixtures) and T2 verifier minors (catalog lookup before
  synthesizing, temperature override documented or removed, unused
  `participants`, missing tests) and T3 verifier minors (`FakeReply`
  default, timeout note, missing retry tests, heuristic limits
  documented). Route: delegated.

## Checks

Backend: `timeout 600 poetry run pytest -q tests`, `poetry run ruff check
.`, `poetry run ruff format --check .`, `poetry run mypy`.
Frontend (`frontend/`): `npm test`, `npm run typecheck`, `npm run lint`,
`npm run build`.

## Progress

- Branch created from aad6be7. Exploration of the failure done (see
  Evidence).

- T1 launched (delegated, one writer). T2 mapped (read-only explorer):
  `DebateConfig` (debate/models.py:76-98, words 20–2000, no model
  field, unknown keys ignored); persisted as JSON
  (debate_repository.py:74/112); `DebateConfigIn` `extra='forbid'`
  (schemas.py:145-163), `DebateConfigOut.of` hand-written list,
  `GET /defaults` (routes/debates.py:48-54). Speaker model
  `spokesperson.model or default_model` (graph.py:542); fact-check
  model global (runner.py:942) and `FactChecker` budgets 1500/2000 never
  forwarded (fact_check.py:308). Speaker `max_tokens = ceil(words ×
  1.6 × 1.25) + metadata_token_allowance` (graph.py:543-547);
  `_ensure_budget` floor uses the same formula (runner.py:951-984).
  `LLMRequest` has no reasoning field; no `finish_reason` anywhere.
  Pricing reusable via `build_pricing(settings).price_for`. Frontend
  form hardcodes 20/2000 (DebateSetupForm.tsx:37,61,67). Tests touched:
  `test_defaults_expose_the_debate_config` (exact dict),
  `test_debate_models.py`, `test_runner.py:154-156` (max_tokens 60),
  `DebateSetupContainer.test.tsx`.

### T2 design decisions (parent)

- The debate's model applies to every speaker (overrides
  `Spokesperson.model`, all `null` in the real catalog); the
  fact-checker uses the debate profile unless `AGORA_FACT_CHECK_MODEL`
  is set.
- Catalog per backend: `fake` → only `fake/debate`; `litellm` →
  curated Gemini profiles. `settings.default_model` missing from the
  catalog → synthesized profile with today's limits (20–2000, current
  factors) so nothing breaks.
- Word limits validated in the create route (not a `DebateConfig`
  validator) so historical configs keep loading.
- Profile: id, label, reasoning effort (`None` = not sent), temperature
  (`None` = not sent), words min/max/default, reasoning headroom tokens
  added to speaker `max_tokens`, fact-check extraction/verification
  budgets. Bigger budgets → bigger metered reservations (more
  `budget_exhausted` pauses with small budgets) — documented.

- T1 done (commit 6d6a836; route: delegated, one writer; edit surface
  extended to `src/agora/knowledge/policy.py` with the user's explicit
  approval). `RetrievalService.search_for_party(query, party_id)`:
  embeds once, party-filtered search (limit `ceil(top_k × share)`) and
  global search (limit `top_k`) in one `to_thread`; own passages first
  (by score, up to the share), then global by score; same `min_score`;
  dedupe; ≤ top_k; char budget skips. Share 0 → plain `search`; party
  without documents → global. Fact-checker `search` unchanged. Setting
  `retrieval_own_party_share` (0.5) wired in `build_retrieval_service`.
  Calibration on a copy of the real index (560 chunks, e5-small): PP
  best housing chunks 0.853–0.877 (> 0.82), yet with a PSOE-worded
  reply in the query the global top 6 had 0 PP → no own-party floor
  needed. RED: 16 failures (TypeError `own_party_share`, missing
  setting); wiring test `test_built_service_honours_the_own_party_
  share_setting` failed before the policy line (`['ufs'] == ['pfn']`).
  GREEN: 1090 passed / 2 skipped; ruff/format clean (241); mypy 228
  clean. Parent spot check: 33 passed. Risk high → independent verifier
  launched. User `.env.example` line: `AGORA_RETRIEVAL_OWN_PARTY_SHARE=0.5`.
  Limit: the query still mixes in the previous speaker's turn.
- T2 launched (delegated, one writer) in parallel with the T1 verifier.
- T1 verifier: **PASS** (33 passed on a detached worktree at 6d6a836).
  Minors deferred to T5: float rounding inflates the quota
  (`ceil(10*0.3) == 4`; default 6×0.5 unaffected); a long own-party
  passage can take most of the char budget (own-first + skip-not-
  truncate); `grounding.py` docstring still says "rank order"; test
  modules import each other's fixtures. Verifier cleanup blocked by the
  permission classifier (left to the user): worktree
  `scratchpad/wt`, stray venv `agora-vCnPpLsU-py3.12`.

- T2 done (commit 6373cdd; route: delegated, one writer; 18 files).
  `llm/catalog.py` profiles:

  | id | label | words (default) | effort | headroom | extraction / verification |
  |---|---|---|---|---|---|
  | fake/debate | Simulado (sin coste) | 20–2000 (300) | — | 0 | 1500 / 2000 |
  | gemini/gemini-flash-lite-latest | Gemini Flash-Lite (económico) | 60–350 (180) | low | 1024 | 2524 / 3024 |
  | gemini/gemini-flash-latest | Gemini Flash (recomendado) | 60–400 (200) | low | 1536 | 3036 / 3536 |
  | gemini/gemini-pro-latest | Gemini Pro (máxima calidad) | 60–500 (250) | low | 2048 | 3548 / 4048 |

  Unlisted `default_model` → synthesized profile (20–2000, 300, no
  effort, 0, 1500/2000) listed first. `GET /api/models` (`id, label,
  reasoning, min_words, max_words, default_words, price_in_eur_per_1k,
  price_out_eur_per_1k, default`); `/defaults` gains `model` and uses
  the profile's `default_words`; `DebateConfig.model` optional, resolved
  id stored on create. Create-route 422s: «El modelo seleccionado no
  está disponible.» / «Con {label}, las palabras por intervención
  deben estar entre {min} y {max}.». Speaker `max_tokens = ceil(words
  × 1.6 × 1.25) + headroom + metadata allowance`; debate model
  overrides `Spokesperson.model`; `_ensure_budget` same formula;
  fact-check uses `profile_for(fact_check_model or debate model)`
  budgets + effort; `reasoning_effort` sent only when set. RED:
  `ModuleNotFoundError: agora.llm.catalog`, missing `reasoning_effort`,
  11 REST tests, defaults test. Changed: `test_defaults_expose_the_
  debate_config` (`model`). GREEN: 1116 passed / 2 skipped; ruff/format
  clean (246); mypy 233 clean. Parent spot check: 24 passed. Risk high
  → independent verifier launched. Limits: profile `temperature=None`
  still falls back to `AGORA_LLM_TEMPERATURE`; headrooms estimated from
  one debate; bigger reservations → earlier `budget_exhausted` with
  small budgets.
- T3 launched (delegated, one writer) in parallel with the T2 verifier.
- T2 verifier: **PASS** (475 passed on catalog/REST/orchestration; LLM
  tests skipped because T3 was editing them). No validation bypass
  (omitted model, `null`, other routes, `set_budget` keeps `model`).
  Minors deferred to T5: fake backend + curated `default_model` →
  `available_profiles` synthesizes 20–2000 while `profile_for` returns
  the curated profile (look up the catalog before synthesizing);
  curated profiles hard-code temperature 0.7 (ignores
  `AGORA_LLM_TEMPERATURE`, undocumented); unused `participants` in
  `_ensure_budget`; missing tests (`model: null`, that mismatch,
  `set_budget` keeps `model`).
- T3 done (commit bc57203; route: delegated, one writer; 15 files,
  ≈ 440 test lines). `LLMResponse.finish_reason` (litellm maps Gemini
  `MAX_TOKENS` → `length` via `_FINISH_REASON_MAP`, stream and
  non-stream); adapter normalizes `length`/`max_tokens` → `length`,
  stream keeps the last non-null; metered passes it through; FakeLLM
  `FakeReply(content, finish_reason)`. Verifier `_complete_parsed`:
  unparseable + (`length`, or unknown reason and open JSON per
  `looks_truncated`) → one retry in the same attempt with
  `min(tokens × 2, 8192)`, metered (own cost record, guard applies);
  second cut → `truncated_output: <stage>`; explicit `stop` →
  `invalid_output`, no retry. Frontend label «La respuesta del
  verificador se cortó por falta de espacio; reintenta la
  verificación.». Speaker `length` → warning log only. RED:
  `FakeReply` ImportError, missing `finish_reason`, FakeLLM kwarg,
  label test. GREEN: 1143 passed / 2 skipped; ruff/format clean (248);
  mypy 235 clean; frontend 328 passed, typecheck/lint ok. Parent spot
  check: 41 passed. Risk high → independent verifier launched.
- T4 launched (delegated, one writer; frontend only) in parallel.
- T3 verifier: **PASS** (181 passed). Verifier uses `complete` (Gemini
  non-stream path maps `MAX_TOKENS` → `length`). Minors deferred to T5:
  litellm turns unknown/missing reasons into `stop`, so the open-JSON
  heuristic rarely runs in production (documented limit); retry runs
  inside the per-attempt timeout (may end as `timeout`; document);
  `FakeReply` defaults to `length` while `FakeLLM` defaults to `stop`
  (surprising default → make `stop`); `looks_truncated` counts brackets
  over the whole text (rare false positive/negative, only without a
  reason); missing tests (cut then non-cut invalid retry →
  `invalid_output`; cancellation during the retry).
- T4 done (commit d83f372; route: delegated, one writer; 14 files,
  ≈ 300 test lines). «Modelo» select (API labels; initial =
  `defaults.model`, else `default` flag, else first); setup refuses to
  render when parties/defaults/models fail or the list is empty
  («No hay modelos disponibles para crear un debate.»); price help
  «Precio por 1000 tokens: entrada … €, salida … €.» / «precio no
  disponible», « Con razonamiento.»; words input bounded by the
  profile (hint «Entre {min} y {max} con este modelo.»), out-of-range
  value reset to `default_words` on model change, in-range kept;
  client message mirrors the server's; `config.model` always posted;
  nested 422 locations mapped to `config.model` /
  `config.max_words_per_intervention` next to their fields; status bar
  «Modelo» (label, fallback id). Estimated cost skipped (would
  mislead without token factors in the API). RED: 13 failures + import
  error. GREEN (`frontend/`): 348 tests (18 files), typecheck/lint exit
  0, build ok. Parent spot check: 348 passed. Risk: frontend only →
  covered by the T5 branch-wide verifier.
- T5 launched (delegated, one writer).
- T5 done (three commits; route: delegated, one writer).
  - 138f1d9 (verifier minors): `_share_of = ceil(round(total ×
    share, 9))` (real case `25 × 0.28` gave 8); own passages limited to
    `ceil(max_chars × share)` chars (best own passage always admitted
    if it fits), unused room released to global (`_own_part`);
    grounding docstring (own block then global); shared test fixtures
    moved to `tests/knowledge/quota.py` / `stack.py`.
    `available_profiles` uses `profile_for(default_model)` before
    synthesizing; Gemini profiles `temperature=None` (settings apply);
    `_ensure_budget` loses `participants`; `FakeReply` defaults to
    `stop`; new tests (`model: null`, `set_budget` keeps model, cut then
    non-cut invalid retry, pause and timeout during the retry). RED:
    `8 == 7`, own-block order, catalog range `(20,2000)` vs
    `(60,400)`, temperature `0.7`, REST range, `FakeReply` default.
  - 20e8c3c: `tests/integration/test_phase42_models_retrieval.py`
    (7): quota share 0.5 vs 0 control; fake-mode models, fake +
    Gemini default (400 → 201, 401 → 422), historical config runs;
    truncation once → verified (two extraction rows, doubled tokens),
    twice → `awaiting_verification` + `truncated_output:
    claim_extraction` → retry → finished. 5 consecutive green runs.
  - 12661a3: architecture.md Phase 4.2 index, token derivation,
    truncated output, retrieval quota details, catalog (temperature
    "settings"), settings rows, 6 known limitations; anchors 85 links,
    0 broken.
  - GREEN after the last commit: 1162 passed / 2 skipped; ruff clean;
    format 252; mypy 239 clean; frontend 348, typecheck/lint/build ok.
    Parent spot check: integration module 7 passed.
- Branch-wide independent verifier: **PASS** — objectives 1–7 MET,
  `_own_part` correct (best own passage admitted, `top_k` cap holds,
  unused budget released), docs spot-check 5/5.

## Verification evidence (close, HEAD 12661a3)

| Command | Result |
|---------|--------|
| `poetry run pytest -q tests` | 1162 passed, 2 skipped (149 s) |
| `poetry run ruff check .` | All checks passed |
| `poetry run ruff format --check .` | 252 files already formatted |
| `poetry run mypy` | no issues in 239 files |
| `npm test` (`frontend/`) | 348 passed (18 files) |
| `npm run typecheck` / `lint` / `build` | clean / clean / built |
| `tests/integration/test_phase42_models_retrieval.py` (parent) | 7 passed; 5 consecutive green runs (writer) |
| Internal anchors in `docs/architecture.md` | 85 links, 0 broken |

## Known limitations (Phase 4.2)

- A skipped own passage (longer than the whole char budget or below
  the floor) still uses an own slot; the next own passage is not tried
  (`max_context_chars >= chunk_size` limits the impact).
- The retrieval query still includes the previous speaker's turn.
- Setup form: words start from `defaults` without the selected
  profile's range when the server default is missing from
  `/api/models` (local validation blocks submit); a server 422 on
  `config.model` stays visible until the next submit.
- Gemini headrooms are estimates from one debate; bigger budgets mean
  bigger metered reservations (earlier `budget_exhausted` with small
  budgets); the truncation retry doubles the reservation and shares
  the attempt timeout.
- litellm maps unknown/missing finish reasons to `stop`, so the
  open-JSON heuristic mainly covers non-litellm adapters.
- No embedding model change (to evaluate later with data).

## Phase 4.2 commits (`git log 51a4cb9..HEAD`)

| Commit | Message |
|--------|---------|
| 6d6a836 | feat(retrieval): reserve a share of passages for the speaking party |
| 6373cdd | feat(llm): curated model profiles with per-debate model and safe word limits |
| bc57203 | feat(verification): detect truncated verifier output and retry once with more room |
| d83f372 | feat(frontend): choose the debate model with its safe word range |
| 138f1d9 | fix: address phase 4.2 verifier findings |
| 20e8c3c | test: end-to-end phase 4.2 scenarios |
| 12661a3 | docs: document phase 4.2 model profiles and party retrieval |
| (this) | docs: record phase 4.2 close evidence |

## User-owned files (suggested, not edited)

- `.env.example`: `AGORA_RETRIEVAL_OWN_PARTY_SHARE=0.5`.
- `README.md`: each debate picks a model from `GET /api/models`
  (fake: `fake/debate`; litellm: Gemini Flash-Lite/Flash/Pro); words
  per turn must fit the model's range; `AGORA_RETRIEVAL_OWN_PARTY_SHARE`
  reserves part of each turn's evidence for the speaker's party.

## Engram mirror

Pending (PreToolUse hook "Claude host session registration could not
be confirmed" since the session resumes).

## Next step

Phase 4.2 is closed. Push, pull request (`single-pr`) and merge are the
user's decisions; Phase 5 requires explicit authorization.
