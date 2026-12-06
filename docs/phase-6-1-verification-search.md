# Phase 6.1 — Fact-checking and web evidence quality

Scope: brief §7 (web search), §8 (fact-checking) and the verifier side of
§13 (tokens). Evidence debate: `134282dcd9514b1da55fb7f9d6f49f13`.

## Root causes

### Claim 9 (`insufficient_evidence` for a cited proposal)

Claim: «se prohíbe abrir centros sin dotación presupuestaria y plantilla
garantizada» (Democracia 21, intervention `3e45f817…`). The speaker cited
`[F2]`. The intervention's stored citations are, in first-appearance
order of the valid markers, `F1 → doc-5c82b54685aa5676:0069` and
`F2 → doc-5c82b54685aa5676:0071`. Chunk `0071` holds «No Más Centros
Sanitarios Fantasma», the passage that states the measure.

Of the candidate causes in the brief:

| Cause | Finding |
|-------|---------|
| Incorrect extraction | No. Quote and restatement are faithful. |
| Missing retrieval results | **Yes.** The verifier re-retrieved passages from the claim text only and never used the intervention's own citations. `0069` ranked first and, with the 3,000-character cap per claim, `0071` never reached the verifier. |
| Context truncation | No. The verifier sees the full chunk text; the 300-character excerpt only applies to display. |
| Incorrect citation resolution | No. `[F2]` resolves correctly to `0071`. |
| Unsupported statement | No. The program supports it. |
| Incorrect verifier decision | No. With the passages it was given, `insufficient_evidence` was correct. |

A diagnostic gap made this harder to find: fact-checker retrieval was not
logged.

### Other §8 findings

- All 10 claims were `party_position` (self-promotion). The extraction
  prompt asked only for the "most relevant and verifiable" claims.
- Deduplication only merged identical normalized text within one
  intervention.
- The verification request repeated the same chunk for every claim that
  retrieved it (`0069` appeared in 5 claim blocks), which accounts for
  most of the 11,626 input tokens.

### §7 findings

The `medicosypacientes.com` article titled «Opinión: …» was classified as
`unknown` because only the domain and path were used. No ranking
preferred primary sources, and results that repeated the same argument
were all kept. Party domains are never passed to the classifier (the
caller in `runner.py` passes none).

## Changes

### Claim extraction (`verification/prompts.py`, `PROMPT_VERSION = fact-check-v3`)

- Priorities: important facts, contested claims, quantitative claims,
  policy outcomes, claims about other parties, and claims that
  materially affect the debate.
- Skip: rhetorical questions, pure opinions, trivial statements, and
  claims equivalent to ones already extracted in the round or verified
  earlier in the debate. Earlier verified propositions (up to 20, most
  recent) are passed in an untrusted `<afirmaciones_previas>` block.
- Important claims are kept even when they are hard to check.
- Kind distinction: «X proposes M» is `party_position`. «M will achieve
  R» is `prediction` (future) or `factual` (an observed effect).
- Structural rule (`service._from_verifier`): for a `factual` claim, a
  passage from a party's program (`source_type = party_program` with a
  party) is downgraded to `context`. Without other decisive evidence the
  verdict becomes `insufficient_evidence` with an explanation saying
  that a program shows what a party proposes, not that a fact or outcome
  is true. Party positions and reference material are unchanged.

### Semantic deduplication (`verification/dedup.py`)

- Local and deterministic: no LLM call and no embedding. Folded stems
  are compared by Jaccard similarity (threshold 0.75), with guards on
  negations, opposing stances (`rechaza`, `deroga`…) and numbers.
  Numbers must match exactly for factual claims. A party position may
  omit numbers that the other claim has (for example the year of a
  program). Claims must also share kind and target party.
- Within a round, equivalent claims form a group. The group gets one
  evidence set: the union of the members' cited chunks plus retrieval
  for the first member. The group gets one verifier entry, and every
  member is persisted as its own claim row with its own
  `intervention_id`, which keeps references to every intervention that
  made the claim.
- Across rounds, a claim equivalent to an earlier verified claim is
  verified on the earlier claim's proposition. The verification cache
  key (text, kind, target, model, prompt version, chunk, content hash
  and temporal-metadata fingerprints) then reuses the earlier verdict
  (`from_cache = true`) only when the evidence, including any newly
  cited chunks, and the temporal context are unchanged. Otherwise the
  claim is verified again.
- No database migration. Counters `claims_deduplicated` and
  `claims_equivalent_to_earlier` appear in the `verification.round`
  log.

### Evidence integrity (`verification/citations.py`, `service._passages`)

- The markers of a claim are those in the sentence(s) that its quote
  spans, plus marker groups right after them. They are mapped to the
  intervention's stored citations: the n-th distinct valid `[Fk]` maps
  to `citations[n]`, and invalid markers are skipped. If the counts do
  not match, nothing is resolved, so the claim is never mapped to the
  wrong chunk.
- Cited chunks are placed first in the claim's passages, within the
  existing limits (4 passages, 3,000 characters). Retrieved passages
  follow. Full text comes from a `ChunkLookup` (`KnowledgeRuntime.
  get_chunk`). Without one, a search restricted to the cited document
  (limit 8) is run and only the cited chunk id is kept.
- The verdict still comes from the verifier, and the prompt never says
  which passage was cited. `insufficient_evidence` and `contradicted`
  stay distinct: the prompt says lack of support is never
  `contradicted`.
- New structured log event `fact_check.retrieval` per claim group:
  `claim_id`, `claim_kind`, `cited_chunk_ids`, and `passages` as
  `[{chunk_id, origin: cited|retrieved, score}]`. It never contains
  text.

### Shared passage table (§13)

The verification request renders each distinct passage once, in a
`<documentos>` table under request-wide markers. Each claim lists its
own markers in `<fragmentos ref="A1">E1, E3</fragmentos>`. Verifier
markers are mapped back to each claim's own `E1..En` before the
deterministic rules, so stored evidence markers, chunk ids and metadata
are unchanged. A marker that belongs to another claim is dropped, like
any unknown marker. External `W` sources stay per claim.

### Web evidence quality (`search/classify.py`, `search/normalize.py`)

- Opinion is detected from a title segment (`Opinión: …`,
  `… | Tribuna | …`, `Columna -`, `Editorial:`, `Cartas al director`) in
  addition to the host and path. A word in running text («la editorial
  Anagrama») does not count.
- Generic `primary_source` rules cover public administrations (`gov`,
  `gob`, `gouv` labels; Spanish regional governments; WHO) and academic
  sources (`edu` and `ac.<cc>` hosts, DOI, PubMed, SciELO, major
  journals, Spanish universities, CSIC, ISCIII). The stored kinds are
  fixed by a database `CHECK` constraint, so academic sources share
  `primary_source`.
- Selection: near-duplicate results (title and snippet Jaccard ≥ 0.8)
  are dropped. At most 2 opinion pieces are kept. Results are ordered by
  tier: official statistics, legislation and primary/academic first;
  then journalism, unknown and party publications; opinion last. The
  provider's order is kept within a tier, and the `max_results` cut
  comes last. Nothing is selected or dropped for political orientation.
  Limits, cost accounting and query-hash deduplication are unchanged.
- Verifier rules for external sources now say that opinion is context,
  not evidence, and that a snippet is not enough for complex empirical
  claims.

## Token measurements

Fixture modelled on the evidence debate: 4 interventions, the 10 real
claim texts (all `party_position`), and program chunks of about 1,400
characters shared between claims. The same fixture was run on the base
commit and on this change (approximate tokens = characters / 4).

| Request | Before | After |
|---------|--------|-------|
| Verification (system + user), chars | 22,131 | 14,110 |
| Verification, approx tokens | ~5,533 | ~3,528 (−36 %) |
| Extraction prompt, chars | 3,132 | 3,999 (+~217 tokens, new rules) |
| Both calls, chars | 25,263 | 18,109 (−28 %) |

On the real claim texts, deduplication merged nothing: the closest pair
scored 0.67, and its second claim adds a distinct detail. The savings
come from the shared table. Fewer near-duplicates are expected from the
extraction rules themselves.

## Limitations

- Lexical equivalence is conservative by design. Paraphrases with
  different vocabulary are not merged.
- Claim-to-marker resolution is by sentence and assumes the citation
  storage order described above. It resolves nothing when counts
  differ.
- Without a `ChunkLookup` wired in, the document-restricted search can
  miss a cited chunk that falls below the retrieval minimum score.
- The fake fact-check responder (`agora.llm.fake_fact_check`) must parse
  the new `<documentos>` / `<fragmentos>` format.
