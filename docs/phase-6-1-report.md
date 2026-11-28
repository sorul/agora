# Phase 6.1 — Final report: real debate quality and reliability

Branch `feat/phase-6-1-debate-quality` (from `main` 1654969). Evidence
debate: `134282dcd9514b1da55fb7f9d6f49f13` (2026-11-28 12:00 UTC = 13:00
local, PP vs Democracia 21, Gemini Flash, Perplexity). Unit details:
`phase-6-1-speakers.md`, `phase-6-1-retrieval.md`,
`phase-6-1-verification-search.md`, `phase-6-1-reliability.md`,
`phase-6-1-evaluation.md`. Feature log: `odd/tasks/phase-6-1-debate-quality.md`.

**Measured** means run here on fixtures or the stored corpus.
**Expected** means it needs a real-provider run, which was not executed
because paid calls need authorization.

## 1. Observations: root cause and outcome

| # | Observation (brief) | Root cause | Outcome |
|---|---|---|---|
| §3 | Analyst phrasing («No consta documentación…», «(versión 1)», numbered sections) | The prompt mandated the literal «No consta documentación de {name} sobre este punto» (`prompts.py`) and required citing version or date "en cada caso". `[hipotético]` marking pushed the speaker into separate sections. No rule against headings existed. | Confirmed and corrected (prompt). Effect in real speech: pending real-provider validation |
| §4 | PP talked about pharmacies instead of privatization | The prompt ordered the speaker to say "no consta" and to stop when own documents were silent. The opening asked to "expose what the documents say". Retrieval returned off-topic chunks (see §5). | Confirmed and corrected. Pending real-provider validation |
| §5 | TOC, unrelated and dependency chunks retrieved | Dense-only ranking with no lexical signal and no TOC filter. The reply query was topic + raw opponent turn (with markers) cut at 1000 chars, never the moderator's question. Running headers were in every D21 chunk. | Confirmed and corrected. Measured: P@6 0.667 → 0.738 |
| §6 | `GESTIîN`, `Clnico`, `quirfanos` | The D21 PDF embeds TrueType fonts with no `/ToUnicode` and no `/Encoding`. pypdf decodes their MacRoman codes as Latin-1, so lowercase accents become invisible C1 controls and uppercase become î/ò/ç. The fault is not in persistence or export. | Confirmed and corrected. Measured: 1254 → 0 suspicious chars. The stored index changes only when the user runs the reprocess script |
| §7 | Three opinion pieces, no statistics | The web query was the moderator's text verbatim («Quiero saber vuestra opinion…»), which invites opinion. Opinion detection was by domain/path only (medicosypacientes "Opinión:" → unknown). Results were not ranked by source type. | Confirmed and corrected (neutral query, title detection, tiering). Source mix: pending real-provider validation |
| §8 | 9 supported claims, near-duplicates, program-presence checks | Extraction had no priorities, and self-promotion counted as `party_position`. Dedup used exact text per intervention only. | Confirmed and corrected |
| §8 | D21 «centros sin dotación» → insufficient_evidence | The verifier re-retrieves by claim text and never received the chunk the speaker cited (`doc-5c82…:0071`). Chunk 0069 ranked first and the 3000-char cap did the rest. The cause was missing retrieval, not truncation: the verifier sees full chunk text, and the 300-char excerpt is display only. The verifier then cited nothing, so no evidence rows were stored. | Confirmed and corrected (cited chunks seeded first; verdict still the verifier's). Pending real-provider validation |
| §9 | Same operating-theatre proposal repeated | The detector compared a speaker only with its own turns. Speakers got no context of what was already argued, and pending challenges carried no content. | Confirmed and corrected (progression context, cross-party `restated` detection, log only) |
| §10 | `[F1]`, `[W1]`, `[hipotético]` in visible text; F mapping lost in export | `[F#]` was rendered raw. `intervention_citations` had no marker column (position = first appearance). The Markdown export had no F labels. | Confirmed and corrected |
| §11 | Challenge 66 pending after stop | `expire_on_finish` only acted on `finished`; stop writes `stopped`. | Confirmed and corrected (also repaired in history by migration 30) |
| §11 | Challenges 63 and 65 answered by the same reply | Both came from PP and targeted D21. The next D21 reply answers every pending challenge from that source. | Expected behavior (regression test added: unrelated sources are never resolved) |
| §12 | 2 "failed or cancelled" calls without usage | Both were the gap early-cut: the speaker wrote a missing-evidence phrase, the stream was closed (`llm.call.cancelled reason=closed_early`), the web search ran, then a retry. Provider tokens were absent because the stream was closed before the usage chunk; the tokens were estimated (`incomplete`). | Expected behavior. Diagnostics corrected (`end_reason`) |
| §13 | 36,166 input tokens; fact-check 11,626 | The fact-check request repeated the same chunks once per near-duplicate claim (chunk 0069 in 5 claims). Speaker prompts carry up to 4000 chars of passages plus recent turns. | Partly corrected (fact-check). See §11 for the speaker trade-off |

## 2. Implemented corrections and modules

- **Speakers** (`orchestration/prompts.py`, `grounding.py`, `graph.py`, `repetition.py`, `llm/fake_responder.py`):
  - «Cómo intervenir» rules: first person, answer first, engage others, argue trade-offs, no headings, lists or boilerplate.
  - Epistemic categories are explicit. A documented position needs `[F#]`. Undocumented views are phrased as the speaker's judgement plus `[hipotético]`, never presented as commitments, and never inferred from ideology.
  - The temporal rule is kept (an old program is not the current position) without forcing version or date mentions.
  - The retrieval query includes the moderator question and strips markers.
  - The neutral web query is `<tema>: datos oficiales, estudios y evaluaciones`.
  - The gap regex only fires on own-party admissions.
  - Pending challenges carry excerpts, and older turns get one line each.
- **PDF and retrieval** (`knowledge/extraction/{pdf,mojibake,layout}.py`, `knowledge/{toc,lexical,quality,retrieval,policy}.py`, `config.py`, `scripts/reprocess_documents.py`, `scripts/retrieval_benchmark.py`, `benchmarks/retrieval/queries.json`):
  - Per-font MacRoman repair, plus a C1-gated text fallback that never rewrites genuine text (verifier probes kept as tests).
  - Running header and footer removal, joining of wrapped and hyphenated lines, and a quality report.
  - TOC filter and hybrid ranking: dense score + 0.02·BM25 over a 4× pool. `min_score` is still checked on the dense score, so irrelevant passages are never forced in.
- **Verification and search** (`verification/{service,prompts,dedup,citations,ports}.py`, `search/{classify,normalize}.py`, `orchestration/fact_check.py`, `llm/fake_fact_check.py`):
  - Claim priorities, and the rule "programs prove proposals, not outcomes" (a party program alone cannot settle a factual claim).
  - Cited chunks are seeded first, and a `fact_check.retrieval` log event records them.
  - Shared passage table.
  - Local, deterministic dedup: direction verbs, negations and numbers must match.
  - Opinion detected by title, primary-source kinds, near-duplicate drop, at most 2 opinion pieces, ordered primary → journalism → opinion.
- **Reliability** (`debate/challenges.py`, `persistence/sqlite/*`, `billing/*`, `analytics/*`, `observability/diagnostic_export.py`, `export/*`, `api/*`, `orchestration/runner.py`, `frontend/src/*`):
  - Terminal statuses expire pending challenges in the same transaction (`debate_stopped`/`debate_finished`/`debate_failed`).
  - Each call stores why it ended.
  - Citation markers are persisted, mapped in exports, and shown in the UI as small links and badges.
- **Evaluation** (`src/agora/evaluation/`, `scripts/evaluate_debate.py`): deterministic, read-only, and no party ranking.

## 3. Prompt examples (key instructions)

| Before | After |
|---|---|
| «Si ningún fragmento de @X trata el tema, dilo explícitamente: «No consta documentación de {name} sobre este punto».» | The literal is gone. When the program does not cover the question, the speaker gives a qualified view of the trade-offs, marked as undocumented. It may say naturally that its program does not detail the point; that sentence still triggers the web search. |
| «indica qué versión o fecha citas en cada caso» | Dates and versions stay in passage headers and citation tooltips. They are mentioned in speech only when the time gap matters. |
| «Todo argumento sin respaldo documental es hipotético: márcalo con [hipotético] y sepáralo de las posiciones documentadas.» | Interpretations are phrased as such («a mi juicio», «si…») and tagged once, inside the same argument. They are never presented as party commitments. |
| Opening: «expón lo que consta en los documentos de {name} … y, si no consta nada, dilo.» | Opening: answer the question directly with the party's position and its reasons. |
| (no form rule) | «Sin títulos, listas, negritas ni fórmulas de apertura o cierre»; first person; engage the other side. |

The full old/new table is in `phase-6-1-speakers.md`. No brief example text is hardcoded anywhere in `src/`; the verifier checked this with grep.

## 4. Retrieval benchmark (measured)

21 queries (7 topics × 3 parties), K=6. Each run builds its own index in a temporary directory; `data/` is never modified.

| config | P@6 | R@6 | coverage | irrelevant | latency mean |
|---|---|---|---|---|---|
| baseline | 0.667 | 0.339 | 1.000 | 0.097 | 28.4 ms |
| improved | 0.738 | 0.383 | 1.000 | 0.114 | 37.5 ms |

- The irrelevant rate rises because more slots get filled.
- Lexical weight 0 gives the best P@6 (0.754); 0.02 gives the best recall. The default is 0.02.
- Differences of about 0.02 are noise at this sample size.
- No TOC chunk reached the top 6, so the benchmark does not exercise the filter. On the 722 corpus chunks it flags exactly the 17 TOC chunks, with no false positives.

## 5. PDF extraction (measured, dry run)

- **democracia_21.pdf:** suspicious chars 1254 → 0. 26 fonts repaired, 74 running lines removed, 615 line breaks joined. GESTIÓN, PÚBLICA, Clínico, quirófanos, Máximo and Reinversión are restored.
- **pp.pdf and psoe.pdf:** no mojibake; headers removed and lines joined.
- **Reprocessing:** `scripts/reprocess_documents.py` is a dry run by default. `--apply --document <id>` reindexes with the API server stopped. Original uploads are never modified.
- **Historical citations** keep their stored excerpts. Chunk ids shift after reprocessing (D21 goes from 107 to 111 chunks), so cited-chunk seeding for old debates falls back to normal retrieval.

## 6. Web search

- The query is neutral and deterministic, with no extra call.
- Opinion is detected by title and by path.
- Official, academic and legislation sources are recognized (as `primary_source`).
- Near-duplicate results are dropped, at most 2 opinion pieces are kept, and results are ordered primary → journalism → opinion.
- Selection never uses political orientation.
- The verifier is told that opinion is context, not evidence, and that a snippet is not enough for complex empirical claims.
- Limits and cost accounting are unchanged.
- `party_publication` remains unused: parties have no website data, and adding it would be a new feature.

## 7. Fact-checking and deduplication

- Claim priorities and skips are as specified in brief §8, with `PROMPT_VERSION` `fact-check-v3` (old verification-cache entries are no longer reused).
- Party-program evidence for a `factual` claim becomes `context`. If nothing else decides the claim, it is `insufficient_evidence`.
- **Dedup:**
  - Stemmed Jaccard ≥ 0.75.
  - Negations, stances and direction verbs must coincide.
  - Numbers must be equal; a party position may omit only a year.
  - Every intervention keeps its own claim row.
  - A verdict is reused through the evidence-fingerprinted cache only.
- **Claim 9:** the cited chunk is now fed to the verifier (regression test). The verdict is still the verifier's.

## 8. Challenge lifecycle

- Pending challenges are expired atomically with the terminal status write, with the reason kept.
- Stopping twice or recovering changes nothing (terminal statuses refuse writes).
- Migration 30 repaired history. On a copy of the real database, only the 4 pending challenges of stopped debates changed (5, 44, 45, 66); paused debates were untouched.
- One reply answering several challenges from the same source is valid. A reply never answers a challenge from an unrelated source (tested).

## 9. Failed and cancelled requests

New `cost_records.end_reason` values:

- `completed`
- Cancellations, which are expected and never counted as errors: `cancelled_web_search_retry`, `cancelled_word_limit`, `cancelled_moderator_{pause,stop,message,ended}`, `cancelled_server_shutdown`, `cancelled_closed_early`, `cancelled`
- Failures: `failed_{provider,timeout,invalid_output,error}`, `interrupted`

Other changes:

- A budget refusal is logged as `llm.call.refused`.
- Analytics adds `failed_calls`, `cancelled_calls` and `end_reasons`.
- Tokens received before a cancellation are still accounted.
- The original two calls would now read `cancelled_web_search_retry`.

## 10. Token consumption (measured on fixtures, characters; tokens ≈ chars/4)

| Request | Before | After |
|---|---|---|
| Fact-check, 10 real claims sharing chunks (T3 fixture) | 22,131 | 14,110 (−36 %) |
| Fact-check round total (same fixture) | 25,263 | 18,109 (−28 %) |
| Intervention prompts, 9 calls (size-test fixture) | 54,960 | 63,443 (+15.4 %) |
| Claim extraction, size-test fixture | 8,939 | 12,058 (+35 %) |
| Fact-check, size-test fixture (1 claim per call) | 10,098 | 11,268 (+12 %) |

- The speaker system prompt grew by about 238 tokens per call because of the new behavior rules. This is a deliberate quality trade-off; duplicated citation rules were removed to offset part of it.
- The fact-check request shrinks where claims share passages, as in the evidence debate. With one claim per call it grows.
- The real per-category distribution of a comparable live debate is still unmeasured: pending real-provider validation.

## 11. Automated test results (final, on bd91aec)

- Backend: `poetry run pytest -q tests` → **1968 passed, 2 skipped** (baseline 1781 passed).
- `ruff check .` clean, `ruff format --check .` clean, `mypy` clean (392 files).
- Frontend: Vitest **478 passed**; `typecheck`, `lint` (oxlint) and `build` clean.
- An independent verifier reproduced the benchmark and migration results. It found 2 blockers (opposite claims merged by dedup; the text fallback rewriting genuine «Ñandú» / Catalan «Ò»), both fixed in bd91aec, with its probes kept as tests.
- Individual commits were not verified one by one; only the branch head was.

## 12. Database migrations

Migration 30 (`persistence/sqlite/migrations.py`):

- Adds `cost_records.end_reason` (nullable).
- Adds `intervention_citations.marker` (nullable; historical rows keep NULL, and markers are inferred and flagged in exports).
- Expires pending challenges of `stopped`/`finished`/`failed` debates, with the matching reason.
- Tested on a fresh database and on a v29 database.
- It runs on the next server start and **changes stored data** (pending → expired for terminal debates only).

## 13. Configuration

New settings, with defaults in `config.py`. `.env.example` was not edited; add these lines manually:

```
AGORA_RETRIEVAL_CANDIDATE_MULTIPLIER=4
AGORA_RETRIEVAL_LEXICAL_WEIGHT=0.02
AGORA_RETRIEVAL_FILTER_TOC=true
```

Diagnostic export `SCHEMA_VERSION` 1 → 2: `errors.failed_or_cancelled_*` is replaced by `errors.failed_llm_calls` / `failed_search_requests` plus `call_outcomes`. No consumer in the repo read the old keys. REST citations gain an additive `marker` field.

## 14. Commits

```
cce1bd8 fix(knowledge): repair MacRoman PDF text and rank passages hybrid
9464de6 feat(verification): verify cited passages and deduplicate claims
4cab065 fix(debate): close challenges on terminal states and trace call ends
c13068b feat(debate): make spokespersons argue naturally and answer first
1ad8995 feat(evaluation): add deterministic debate quality report
bd91aec fix(quality): keep genuine text, opposite claims and run notes apart
```

(plus the report commit). Nothing was pushed or merged.

## 15. Known limitations

- Dedup is lexical, so paraphrases are not merged. Its direction lexicon is Spanish and limited.
- Marker resolution for cited chunks needs citations stored in first-appearance order; nothing is resolved when the counts differ.
- `restated` repetitions are logged and fed back to the prompt but not shown in the UI, and they are lost on restart.
- The narrowed gap regex could miss own-party admissions phrased as «de <Nombre>».
- The neutral web query changes the cached search equivalence.
- Hyphen joining removes the hyphen of a genuine compound split at a line end. Section running titles are removed together with headers.
- The benchmark is small and its relevance is pattern-annotated.
- The frontend analytics view still shows only the combined failed/cancelled count.
- A cited chunk larger than the passage character budget is skipped.
- The evaluation proxies (question overlap, novelty) are weak for short questions. Depth and fidelity need the human checklist.
- No `party_domains`, so `party_publication` sources are never identified.

## 16. Requires real-provider validation

- Spokesperson naturalness and direct answers with Gemini.
- Source mix returned by Perplexity for neutral queries.
- The verdict of the D21 «centros sin dotación» claim now that the cited chunk is provided.
- Dedup effect on a live round.
- The real token distribution of a comparable debate.

## 17. Manual acceptance

Run the scenario in `phase-6-1-evaluation.md`:

1. Stop the server.
2. Dry-run, then apply, `scripts/reprocess_documents.py` for `doc-5c82b54685aa5676`.
3. Re-run the healthcare debate with the same configuration and question.
4. Compare `scripts/evaluate_debate.py` output against the recorded baseline: 16 analyst phrases, 6 headings, 4 bullets, 9,042 input tokens per published turn.
5. Check the listed UI, export and challenge expectations.
