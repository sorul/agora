# Phase 6.1 — Real debate quality and reliability

Objective: fix the quality defects seen in the real healthcare debate
(brief: `odd/tasks/phase-6-1-brief.md`, verbatim). Branch
`feat/phase-6-1-debate-quality` from `main` (1654969). Delivery
`ask-on-risk`. Runners: `poetry run pytest`, Vitest; `make check`.

## Specs

Section numbers refer to the brief; read each section verbatim. Evidence
debate: `134282dcd9514b1da55fb7f9d6f49f13` (created 12:00 UTC = 13:00
local, stopped).

- **S1** §3 Naturalness: "Speak naturally in the first person as
  simulated party representatives", "Respond explicitly to the
  moderator's question", "Avoid unnecessary numbered sections and
  headings"; "Do not hardcode these examples into production responses."
- **S2** §4 Argumentative freedom: distinguish "Official documented
  positions / Reasoned interpretations / Hypothetical proposals /
  Empirical factual claims / Predictions and opinions"; "A reasoned
  interpretation must never be presented as an official party
  commitment"; "The absence of documentary evidence must not prevent
  meaningful participation in the debate."
- **S3** §5 Retrieval: TOC filtering, header removal, improved queries,
  hybrid lexical+semantic ranking; "Do not implement healthcare-specific
  hardcoded retrieval rules"; reproducible benchmark (P@K, R@K,
  coverage, irrelevant rate, latency) over Healthcare, Housing,
  Taxation, Electoral reform, Judicial independence, Immigration,
  Energy, baseline vs improved.
- **S4** §6 PDF: repair `GESTIîN`, `PòBLICA`, `Clnico`, `quirfanos`;
  "Detect suspicious extraction quality"; "Avoid silently corrupting
  valid text"; "Provide a safe way to reprocess affected documents and
  rebuild their embeddings"; "Do not automatically destroy or overwrite
  the user's document corpus"; regression fixtures.
- **S5** §7 Web search: "Search queries must be neutrally formulated";
  prefer official statistics/studies; "Opinion articles may provide
  context but must not substitute for empirical evidence"; "Preserve
  the existing web search limits and cost accounting."
- **S6** §8 Fact-checking: claim selection priorities; semantic
  deduplication reusing verdicts and "Preserve references to every
  intervention that made the claim"; evidence integrity of the D21
  "centros sin dotación" claim; "Do not change the verdict simply
  because the spokesperson supplied a citation."
- **S7** §9 Repetition/progression: already-discussed arguments,
  unresolved questions; "Do not regenerate interventions
  indefinitely"; no credibility scores.
- **S8** §10 Citations: interactive unobtrusive references for
  `[F1]` `[W1]` `[hipotético]`; "Ensure Markdown and JSON exports retain
  an unambiguous mapping between claims, reference identifiers and
  sources"; historical compatibility.
- **S9** §11 Challenges: "Close unresolved challenges when a debate
  reaches a terminal state", "Preserve the reason for closure",
  idempotent.
- **S10** §12 Calls: "Improve diagnostics to distinguish failed,
  cancelled and successfully completed requests"; "Do not classify
  expected moderator cancellations as application errors."
- **S11** §13 Tokens: measure distribution; "Report before-and-after
  token consumption on comparable fixtures."
- **S12** §14 Evaluation framework (deterministic checks, annotated
  fixtures, scripted FakeLLM, human-readable report); no rankings.
- **S13** §15 Tests + full suites + checks; FakeLLM/fake search only;
  manual acceptance scenario. §18 final report.

## Tasks

| ID | Specs | Route | Status | Commit |
|----|-------|-------|--------|--------|
| T0 | all | inline | done (investigation, see L2) | — |
| T1 | S1 S2 S7 S11 (speaker side) + speaker web query (S5) | delegated writer (parallel) | done | c13068b |
| T2 | S3 S4 | delegated writer (parallel) | done | cce1bd8 |
| T3 | S5 (search/*) S6 S11 (verifier side) | delegated writer (parallel) | done | 9464de6 |
| T4 | S8 S9 S10 | delegated writer (parallel) | done | 4cab065 |

Seams the parent closes after the writers: populate `Citation.marker`
(`F{n}`) in `grounding.py`; pass the gap-retry end reason from
`graph.py` to the metered client; `party_domains` in `runner.py:1418`.
| T5 | S11 S12 S13 | inline (seam check, eval, report) + delegated integration fixer | done | 1ad8995, bd91aec, report |

Route evidence: Writer trigger (a) — four independent units with
disjoint edit surfaces, each several files and 100+ lines, launched
together; parent owns git, one seam check (full suite) at the end.

## Log

- **L1** (2026-11-28) User request: the full brief, verbatim in
  `odd/tasks/phase-6-1-brief.md`.
- **L2** (2026-11-28) Root causes established from the DB, logs and code:
  - Naturalness (S1/S2): `prompts.py` orders «No consta documentación
    de {name} sobre este punto» (:540, :611), "indica qué versión o
    fecha citas" (TEMPORAL_RULES :126-140), `[hipotético]` marking that
    separates sections (:545); opening asks to "expón lo que consta en
    los documentos" (:478). No form rule against headings. Prompt
    problem, compounded by retrieval.
  - Retrieval (S3): dense-only e5-small, min_score 0.82, no lexical
    signal, no TOC filter; running headers in every D21 chunk; reply
    query = topic + raw opponent turn (with markers) cut at 1000 chars,
    never the moderator's directed question (`grounding.py:183-193`).
    TOC chunk `pp.pdf` p.7 retrieved for PP reply.
  - PDF (S4): D21 fonts lack ToUnicode/Encoding; pypdf decodes MacRoman
    codes as Latin-1. Lowercase accents become C1 controls (U+0087 á,
    U+008E é, U+0092 í, U+0097 ó, U+009C ú, U+0096 ñ…), uppercase become
    î→Ó, ò→Ú, ç→Á, Ñ→—, É→…; stored in Qdrant payload as-is. No
    alternative extractor installed; text is repairable.
  - Web (S5): query = moderator text verbatim ("Quiero saber vuestra
    opinion sobre la privatizacion de la salud."); no neutral
    reformulation; title-based opinion detection missing
    (medicosypacientes "Opinión:" → unknown); no kind-aware ranking.
  - Fact-check (S6): all claims `party_position`; dedup exact-text and
    per-intervention only; verifier re-retrieves by claim text and never
    uses the intervention's own cited chunk. Claim 9 cited chunk
    `doc-5c82b54685aa5676:0071` ([F2]) which holds "No Más Centros
    Sanitarios Fantasma"; the verifier got other chunks (0069 ranked
    first, 3000-char cap) and returned insufficient_evidence with no
    cited markers → 0 evidence rows. Root cause: missing retrieval of
    the cited passage (not truncation: the verifier sees full chunk
    text; the 300-char limit is display only). Fact-checker retrieval
    is not logged (diagnostic limitation).
  - Tokens (S11): fact_check 11,626 tokens = ~10 near-duplicate claim
    blocks each repeating the same chunks (0069 in 5 claims).
  - Repetition (S7): detector only compares a speaker with its own
    turns; no cross-party "same proposal" context; pending challenges
    passed to speakers without content.
  - Citations (S8): `[F#]` left raw in UI; `intervention_citations` has
    no marker column (position = first-appearance), Markdown export
    lists citations without F labels → mapping lost; W markers kept.
  - Challenges (S9): stop sets STOPPED; `expire_on_finish` only acts on
    FINISHED → challenge 66 left pending. Challenges 63 and 65 (both PP
    → D21) answered by D21's next reply 3e45…: valid by design (one
    reply may answer several challenges from the same source).
  - Calls (S10): both extra calls are the gap early-cut (speaker wrote a
    "no consta" phrase, stream closed early, web search, retry) logged
    `llm.call.cancelled reason=closed_early`, cost `incomplete`
    (estimated=1). Expected behavior, not provider errors; cost records
    do not store why a call ended.
- **L3** (2026-11-28) Baseline on 1654969 before any source edit:
  `poetry run pytest -q tests` → 1781 passed, 2 skipped (220 s).
  T1–T4 launched as parallel writers.
- **L4** (2026-11-28) T3 returned: claim priorities + proposal/outcome rule
  (fact-check-v3), local lexical dedup (`verification/dedup.py`), cited
  chunks seeded first (`verification/citations.py`, log
  `fact_check.retrieval`), shared passage table (verification request
  22,131 → 14,110 chars, −36 %; round −28 %), search title-based opinion
  detection, primary-source kinds, near-duplicate drop, max 2 opinions,
  tiered ordering. Parent applied the new `llm/fake_fact_check.py`
  (out of T3 surface). Seams added: `chunks=` for RoundFactCheckStage
  in runner.py (~1368); `party_domains` (runner.py:1418);
  `SPEAKER_DIGEST` in golden tests after T1.
- **L5** (2026-11-28) T4 returned: terminal statuses expire pending
  challenges in the status transaction (`debate_stopped` /
  `debate_finished` / `debate_failed`), migration 30 repairs historical
  terminal debates and adds `cost_records.end_reason` and
  `intervention_citations.marker`; end reasons (completed / cancelled_* /
  failed_*), analytics failed vs cancelled, diagnostic export schema v2;
  `[F#]`/`[W#]` superscript links, epistemic badges, Markdown/JSON
  marker mapping with inferred-marker fallback. Observation 63/65
  answered by one reply: valid by design. Risk items 1 (stored data
  repair), 3 (diagnostic export keys), 4 (cancel-reason registry).
  Seams: grounding.py marker, graph.py `call_end_reason`.
- **L6** (2026-11-28) T1 returned: «Cómo intervenir» rules, no
  mandated «No consta…», epistemic categories, retrieval query with the
  moderator question and without markers, neutral web query
  (`: datos oficiales, estudios y evaluaciones`), gap regex limited to
  own-party admissions, challenge excerpts, `restated` cross-party
  detection (log only). System prompt 3,616 → 4,569 chars (+~238 tokens
  per call). T2 returned: per-font MacRoman repair + C1 fallback
  (D21 1254 → 0 suspicious chars), running header/footer removal, line
  joins, TOC filter (17/722 chunks flagged, 0 false positives), hybrid
  dense + 0.02·BM25 rerank of a 4× pool; benchmark 21 queries K=6:
  P@6 0.667 → 0.738, R@6 0.339 → 0.383, irrelevant 0.097 → 0.114;
  `scripts/reprocess_documents.py` dry-run by default. Parent applied
  seams: Citation.marker in grounding.py, `call_end_reason` in
  graph.py, `chunk_lookup` runner/app. `party_domains` NOT wired:
  parties have no website data (new feature, out of scope).
- **L7** (2026-11-28) Full suite after units + seams: 43 failed, 1904
  passed (fake fact-check/extraction drift, fake speaker text shifts,
  migration 30 upgrade, prompt-size baseline, golden digest). Integration
  fixer delegated (context backstop). Frontend: 478 passed, typecheck,
  lint, build clean. T5 evaluation framework added
  (`src/agora/evaluation/`, `scripts/evaluate_debate.py`, 6 tests):
  real debate baseline = 16 analyst phrases, 6 headings, 4 bullets,
  9,042 input tokens per published turn; manual acceptance in
  `docs/phase-6-1-evaluation.md`.
- **L8** (2026-11-28) Integration fixer: 43 → 0 failures (fake drift and
  intended shifts; no assertion weakened; fake responder seeded by call
  count + speaker). Commits cce1bd8, 9464de6, 4cab065, c13068b, 1ad8995.
  Independent verifier (risk items 1, 3, 4): S1-S3, S5, S7-S10, S12 met;
  blockers B1 dedup merged opposite claims, B2 text fallback rewrote
  genuine «Ñandú»/Catalan «Ò»; non-blocking pause-note race. One
  correction batch bd91aec fixed all three; recheck: D21 1254 → 0 kept,
  full suite 1968 passed / 2 skipped, ruff/mypy clean; frontend 478
  passed, build clean. RDD off globally (no native review). Final report
  `docs/phase-6-1-report.md`. Next: user decisions (push/PR/merge,
  `.env.example` lines, reprocess --apply, real-provider acceptance run).
