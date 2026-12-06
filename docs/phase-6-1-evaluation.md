# Phase 6.1 — Debate quality evaluation and manual acceptance

## Evaluation framework

`src/agora/evaluation/` scores how the **application** behaves. It never
scores the parties: there is no ranking, no credibility score, no voting
recommendation, and no LLM judges its own output.

```
poetry run python scripts/evaluate_debate.py <debate-id> [--database data/agora.db]
```

The database is opened read-only (`mode=ro`). The report is Markdown.

| Dimension (brief §14) | Measure | Kind |
|---|---|---|
| Naturalness | analyst phrases («no consta documentación», «en los fragmentos aportados», «(versión N)», «certezas documentales», «conviene analizar metódicamente», …), headings, bullets | deterministic |
| Relevance to the question | share of the question's content words used by the turn | proxy |
| Contribution of new information | share of the turn's word trigrams never said earlier in the debate | proxy |
| Citation correctness | invalid citation markers dropped by validation | deterministic |
| Uncertainty handling | count of epistemic markers (`[hipotético]`, `[sin verificar]`) | deterministic |
| Token efficiency | input/output tokens, input tokens per published turn | ledger |
| Operational reliability | calls by end reason (`end_reason`, or `accounting_status` on databases not yet migrated) | ledger |
| Documentary retrieval quality | `scripts/retrieval_benchmark.py` (P@K, R@K, coverage, irrelevant rate, latency) | annotated fixtures |
| Verification accuracy / evidence quality | `tests/verification/test_debate_quality.py`, `tests/search/test_evidence_quality.py` | scripted FakeLLM / fake search |
| Argumentative depth, documentary fidelity, responsiveness to others | human checklist below | human |

Tests: `tests/evaluation/test_checks.py` (fixtures quote the real
pre-6.1 turns).

## Baseline: the real healthcare debate

Debate `134282dcd9514b1da55fb7f9d6f49f13` (2026-11-28, Gemini Flash,
Perplexity, PP vs Democracia 21), produced before phase 6.1:

| # | speaker | words | analyst phrases | headings | bullets | markers | epistemic | question overlap | novelty |
|---|---|---|---|---|---|---|---|---|---|
| 1 | pp | 193 | 2 | 0 | 0 | 6 | 1 | 1.00 | 1.00 |
| 2 | democracia21 | 270 | 4 | 3 | 4 | 6 | 1 | 1.00 | 0.94 |
| 3 | pp | 253 | 5 | 0 | 0 | 6 | 2 | 1.00 | 0.83 |
| 4 | democracia21 | 294 | 5 | 3 | 0 | 8 | 2 | 0.50 | 0.78 |

Totals: 16 analyst phrases, 6 headings, 4 bullets, 36,166 input / 4,568
output tokens over 9 calls (9,042 input tokens per published turn),
calls: 7 actual, 2 incomplete (both gap early-cuts before the web
retry).

The question-overlap proxy is weak for short questions (two content
words): PP's opening scores 1.00 while it talked about pharmacies. That
is why depth and fidelity stay in the human checklist.

The post-6.1 values can only be measured on a new real-provider run
(not executed: paid calls need explicit authorization).

## Manual acceptance scenario (real providers)

Preconditions: `make stop`; reprocess the Democracia 21 document first
(see `docs/phase-6-1-retrieval.md`):

```
poetry run python scripts/reprocess_documents.py            # dry run
poetry run python scripts/reprocess_documents.py --apply --document doc-5c82b54685aa5676
```

1. `make dev`. New debate: PP and Democracia 21, model
   `gemini/gemini-flash-latest`, fact-checking on, web search on
   (Perplexity), topic «Quiero saber vuestra opinion sobre la
   privatizacion de la salud.» — the same wording as the original.
2. Let the openings run, then resume twice so each party replies once,
   then stop. Same shape as the original (4 published turns).
3. Run `scripts/evaluate_debate.py <new-id>` and compare with the
   baseline table.

Expected (to verify, not yet measured):

- 0 analyst phrases, 0 headings and bullets.
- Each opening states a position on privatization in the first
  sentences. Undocumented views are phrased as the speaker's judgement
  and carry a `[hipotético]` badge.
- No «(versión 1)» or publication dates in speech. Dates and versions
  are still visible in the citation tooltips.
- `[F#]`/`[W#]` show as small superscript links; hovering shows
  file/page/excerpt or publisher/kind.
- D21 citations read «Máximo», «Quirófanos», «Reinversión» (no
  mojibake).
- PP retrieval no longer returns the page-7 table of contents.
- The web query stored in `external_searches` is neutral («privatización
  de la salud: datos oficiales, estudios y evaluaciones»). Sources are
  ordered primary → journalism → opinion, with at most 2 opinion
  pieces.
- Fact-check: the D21 «centros sin dotación presupuestaria» claim is
  verified against chunk `…:0071` (log event `fact_check.retrieval`,
  origin `cited`). The verdict is whatever the verifier decides.
- Near-duplicate claims share one verification (fewer verifier input
  tokens than 11,626 for a comparable round).
- After stop, the challenges panel shows no pending challenge. Stored
  rows are `expired` with reason `debate_stopped`.
- Analytics and the diagnostic export show the gap early-cut as
  `cancelled_web_search_retry` (not an error).
- The Markdown export lists `[F2] democracia_21.pdf, p. 28 — «…»`.

Human checklist (score each turn 0–2, application behavior only):
answers the moderator first; engages the other party's argument;
explains reasons and trade-offs; marks undocumented views as such;
does not restate a proposal already made without new reasoning.
