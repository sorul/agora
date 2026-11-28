# Agora — Phase 6.1: Real Debate Quality and Reliability

## 1. Context and objective

Agora has completed its original development roadmap, including Phase 6.

The application has now been tested with real providers:

- LLM: `gemini/gemini-flash-latest`
- Web search: `perplexity/search`
- Participants: PP and Democracia 21.
- Topic: healthcare privatization.
- Published interventions: 4.
- Total cost: approximately €0.0453.
- Fact-checking enabled.
- Web search enabled.

The infrastructure appears operational, but the quality of the debate reveals significant shortcomings.

The main problem is that political spokespersons behave like documentary analysts rather than natural, knowledgeable political representatives.

Your objective is to investigate and correct these shortcomings without weakening factual integrity, political neutrality, documentary grounding or budget controls.

Do not introduce unrelated features or redesign the application.

## 2. Initial investigation

Before implementing changes:

1. Review the current architecture and previous phase reports.
2. Inspect the latest real debate transcript and available diagnostic logs.
3. Locate the healthcare debate created on November 28, 2026, at approximately 13:00 local time.
4. Inspect the corresponding persisted debate, retrieval results, search results, cost records and operational traces.
5. Review the actual spokesperson prompts.
6. Review the document ingestion and retrieval pipeline.
7. Review the fact-checking and claim extraction prompts.
8. Review web search query generation.
9. Review repetition detection and challenge resolution.
10. Establish the root cause of each observed problem.

The observations below are symptoms, not confirmed root causes.

Do not assume that every problem can be solved through prompt engineering.

If diagnostic information is unavailable, explicitly document the limitation and continue using the available evidence.

## 3. Political spokesperson naturalness

### Observed problem

Spokespersons repeatedly use expressions such as:

- «No consta documentación sobre este punto».
- «En los fragmentos aportados».
- «En el documento de 2026 (versión 1)».
- «Conviene analizar metódicamente la evidencia disponible».
- «Certezas documentales».

They frequently structure their interventions as formal documentary reports instead of participating in a political debate.

### Required behavior

Spokespersons must:

- Speak naturally in the first person as simulated party representatives.
- Defend their documented proposals directly.
- Respond explicitly to the moderator's question.
- Address arguments raised by other participants.
- Develop arguments rather than merely enumerate proposals.
- Explain the rationale behind documented policies.
- Acknowledge uncertainty naturally.
- Avoid repetitive introductions and conclusions.
- Avoid unnecessary numbered sections and headings.
- Maintain differentiated communication styles without resorting to caricatures.

Technical information about retrieval, document versions and verification must remain accessible through citations and diagnostics, rather than dominating the spoken intervention.

### Example

Undesirable:

«En el programa de Democracia 21 publicado el 14 de noviembre de 2026 (versión 1), no existe un posicionamiento explícito de rechazo o defensa ideológica de la privatización».

Preferred:

«Nuestra propuesta es aprovechar mejor los recursos de la sanidad pública. Si quedan horas disponibles en los quirófanos después de atender a los pacientes públicos, podemos alquilarlas a aseguradoras y reinvertir esos ingresos en reducir las listas de espera. La prioridad debe seguir siendo el paciente de la sanidad pública».

The preferred example must remain grounded in the actual party documentation.

Do not hardcode these examples into production responses.

## 4. Argumentative freedom with epistemic safeguards

### Observed problem

When the retrieved documents do not explicitly answer the moderator's question, the spokesperson frequently refuses to develop a meaningful argument.

In the healthcare debate, the PP spokesperson discussed pharmacies, pharmaceutical research and dependency funding instead of developing a substantive position on healthcare privatization.

### Required behavior

Allow spokespersons to construct reasoned arguments based on:

- Documented party proposals.
- Explicitly documented political principles.
- Relevant factual evidence.
- Logical consequences and trade-offs.
- Arguments presented by other participants.
- Clearly identified hypothetical scenarios.

Distinguish between:

1. Official documented positions.
2. Reasoned interpretations.
3. Hypothetical proposals.
4. Empirical factual claims.
5. Predictions and opinions.

A reasoned interpretation must never be presented as an official party commitment.

Do not infer an official position merely from a party's ideological classification.

When no documented position exists, the spokesperson may discuss the policy trade-offs and provide a qualified simulated perspective, without inventing commitments.

The absence of documentary evidence must not prevent meaningful participation in the debate.

Preserve the visible distinction between simulation and official political positions.

## 5. Documentary retrieval quality

### Observed problems

The retrieval pipeline returned:

- Table-of-contents fragments.
- General healthcare proposals unrelated to privatization.
- Dependency-related material instead of healthcare management policies.
- Fragments that did not adequately support the requested topic.

### Investigation

Inspect:

- Query generation.
- Embedding preprocessing.
- Similarity thresholds.
- Document and party filters.
- Chunk size and overlap.
- Retrieval limits.
- Context truncation.
- Ranking strategy.
- Query expansion.
- Document structure and metadata.

Determine whether the problem originates from retrieval, document coverage or prompt interpretation.

### Required improvements

Evaluate and implement the smallest effective combination of:

- Filtering or penalizing table-of-contents fragments.
- Removing repeated headers and footers.
- Section-aware chunking.
- Improved retrieval queries.
- Query expansion using relevant synonyms.
- Hybrid lexical and semantic retrieval.
- Reranking.
- Neighboring chunk expansion.
- Party-aware retrieval.
- Retrieval fallback when evidence is insufficient.

Prefer existing components and local processing.

For example, a query about healthcare privatization should consider related concepts such as:

- Public-private partnerships.
- Healthcare outsourcing.
- Private hospital management.
- Healthcare concessions.
- Healthcare agreements.
- Public healthcare management.
- Private insurance.
- Waiting lists.

Do not implement healthcare-specific hardcoded retrieval rules. Improvements must generalize to other political topics.

Do not force the retrieval of irrelevant evidence just to satisfy a minimum result count.

### Evaluation

Create a small reproducible retrieval benchmark using the existing political documents.

Include different topics:

- Healthcare.
- Housing.
- Taxation.
- Electoral reform.
- Judicial independence.
- Immigration.
- Energy.

Measure:

- Precision at K.
- Recall at K, when reference passages are annotated.
- Relevant passage coverage.
- Irrelevant retrieval rate.
- Retrieval latency.

Compare the baseline and the improved implementation.

## 6. PDF extraction and text normalization

### Observed problem

The Democracia 21 PDF contains corrupted extracted characters, including:

- `GESTIîN`
- `PòBLICA`
- `Clnico`
- `quirfanos`

This affects readability, embeddings, retrieval quality and exported citations.

### Required improvements

Investigate whether corruption originates from:

- PDF font encoding.
- Missing or incorrect Unicode mappings.
- PDF extraction libraries.
- Text normalization.
- Database persistence.
- Export serialization.

Evaluate alternative extraction or repair strategies where appropriate.

Requirements:

- Preserve Spanish accents and special characters.
- Preserve the original meaning.
- Preserve page references.
- Remove unnecessary line breaks and broken word hyphenation.
- Normalize repeated headers and footers.
- Detect suspicious extraction quality.
- Avoid silently corrupting valid text.
- Preserve the original uploaded document.

Add regression fixtures reproducing the observed encoding issues.

Provide a safe way to reprocess affected documents and rebuild their embeddings.

Do not automatically destroy or overwrite the user's document corpus.

Historical citations must remain compatible.

## 7. Web search quality and neutrality

### Observed problem

A single Perplexity search returned three sources:

- An opinion article from El País.
- An opinion article from La Voz del Sur.
- An opinion column from Público.

All three were critical of healthcare privatization.

No official statistics, scientific studies or comparative empirical analyses were retrieved.

The application correctly identified these sources as opinions, but the evidence selection was insufficient.

### Required improvements

Improve search planning and evidence selection.

Prefer, when relevant:

- Official statistics.
- Scientific publications.
- Systematic reviews.
- Public administration reports.
- Legislation.
- Independent audits.
- Primary documents.
- Methodologically transparent research.

Opinion articles may provide context but must not substitute for empirical evidence.

Search queries must be neutrally formulated.

Avoid queries that implicitly assume a conclusion.

When investigating contested policies:

- Consider relevant competing explanations.
- Search for evidence concerning benefits, drawbacks and trade-offs.
- Avoid retrieving multiple sources that merely repeat the same argument.
- Distinguish source diversity from evidence quality.
- Do not artificially balance evidence when the available research is asymmetric.
- Do not select or exclude evidence solely because of its political orientation.

Evaluate source relevance, provenance, publication date and source type.

Do not treat search snippets as sufficient evidence for complex empirical claims.

Preserve the existing web search limits and cost accounting.

Additional searches must be justified by their expected information value.

## 8. Fact-checking improvements

### Observed problems

The healthcare debate produced:

- 9 supported claims.
- 1 claim with insufficient evidence.
- 0 detected contradictions.

Several verified claims were substantially equivalent.

The verifier primarily checked whether proposals appeared in electoral programs, rather than evaluating meaningful factual claims related to the topic.

### Required behavior

Distinguish between:

- Verification of a documented party proposal.
- Verification of an empirical factual claim.
- Verification of numerical or statistical information.
- Verification of historical statements.
- Predictions.
- Opinions.
- Hypothetical arguments.

A party program can establish that a party proposes a measure, but it does not establish that the measure will achieve its intended outcome.

### Claim extraction

Improve claim selection to prioritize:

- Important factual claims.
- Contested assertions.
- Quantitative statements.
- Claims about policy outcomes.
- Claims about other parties.
- Claims that materially affect the debate.

Avoid spending verification resources on:

- Rhetorical questions.
- Pure opinions.
- Trivial statements.
- Previously verified equivalent claims.

Do not omit important claims merely because they are difficult to verify.

### Semantic deduplication

Investigate duplicate or near-duplicate claims across interventions.

Reuse previous verification results when:

- The factual proposition is equivalent.
- The relevant evidence has not changed.
- The temporal context remains applicable.
- No new contradictory evidence has appeared.

Preserve references to every intervention that made the claim.

### Evidence integrity

Investigate the Democracia 21 claim concerning the prohibition of opening healthcare centers without guaranteed funding and staffing.

The spokesperson cited its program, but the verifier returned `insufficient_evidence`.

Determine whether this was caused by:

- Incorrect extraction.
- Missing retrieval results.
- Context truncation.
- Incorrect citation resolution.
- An unsupported statement.
- An incorrect verifier decision.

Do not change the verdict simply because the spokesperson supplied a citation.

Maintain the distinction between insufficient evidence and factual contradiction.

## 9. Repetition and debate progression

### Observed problem

Both participants repeatedly discussed the same proposal concerning the rental of unused public operating theatre capacity.

Subsequent interventions provided limited new information.

### Required improvements

Review whether the existing repetition detector identifies:

- Repeated factual content.
- Paraphrased arguments.
- Repeated unanswered questions.
- Repeated requests for clarification.
- Circular exchanges.
- Arguments that fail to introduce new information.

Improve debate progression through:

- Better use of unresolved questions.
- Explicit identification of already discussed arguments.
- Concise context about previous positions.
- Instructions to contribute new reasoning or evidence.
- Coordinator decisions that discourage circular exchanges.

Repeated references must remain allowed when they provide meaningful clarification, rebuttal or new evidence.

Do not regenerate interventions indefinitely.

Do not introduce political credibility scores or party rankings.

## 10. Citation presentation and traceability

### Observed problems

Visible interventions contain markers such as:

- `[F1]`
- `[F2]`
- `[W1]`
- `[hipotético]`

These interrupt the natural reading experience.

Additionally, exported local citations do not clearly preserve the mapping between visible reference identifiers and the corresponding source passages.

### Required improvements

Separate spoken content from citation presentation.

Evaluate the existing frontend and export formats.

Requirements:

- Preserve inline citation associations.
- Make citations accessible through unobtrusive interactive references.
- Keep technical identifiers out of the main spoken text where possible.
- Clearly identify external sources.
- Clearly identify hypothetical or interpretative statements.
- Preserve epistemic distinctions without repetitive literal markers.
- Preserve historical compatibility.
- Ensure Markdown and JSON exports retain an unambiguous mapping between claims, reference identifiers and sources.

Do not remove evidence references merely to make the debate more readable.

## 11. Challenge lifecycle

### Observed problems

After the moderator stopped the debate, one challenge remained in the `pending` state.

Additionally, two challenges from different interventions were marked as answered by the same intervention identifier.

### Required investigation

Determine whether both behaviors are valid under the intended challenge lifecycle.

Verify:

- Whether one intervention can legitimately answer multiple challenges.
- Whether semantic resolution is correctly associated with each challenge.
- Whether stopping a debate must close pending challenges.
- Whether terminal debates can contain actionable pending challenges.
- Whether historical and resumed debates behave consistently.

### Required improvements

If the observed behavior is incorrect:

- Close unresolved challenges when a debate reaches a terminal state.
- Preserve the reason for closure.
- Prevent accidental resolution of unrelated challenges.
- Maintain transactional consistency.
- Ensure idempotent recovery.
- Preserve previous challenge history.

Add focused regression tests.

## 12. Failed and cancelled LLM calls

### Observed problem

The healthcare debate recorded:

- 6 spokesperson LLM calls.
- 4 published interventions.
- 2 failed or cancelled calls.
- 2 calls without provider-reported token usage.

The transcript alone does not establish whether these calls represent an actual defect.

### Required investigation

Inspect logs, cost records and operational events.

Determine whether the additional calls resulted from:

- Moderator pause or stop.
- Parallel generation cancellation.
- Provider errors.
- Timeouts.
- Retries.
- Invalid output.
- Budget restrictions.
- Another execution condition.

Improve diagnostics to distinguish failed, cancelled and successfully completed requests.

Preserve accurate accounting for any tokens consumed before cancellation.

Do not classify expected moderator cancellations as application errors.

## 13. Token efficiency

The observed debate consumed approximately:

- 36,166 input tokens, including estimates.
- 4,568 output tokens, including estimates.

This is a significant amount of context for four published interventions.

Investigate the distribution of input tokens across:

- System prompts.
- Party personas.
- Documentary passages.
- External evidence.
- Transcript history.
- Fact-checking instructions.
- Claim extraction instructions.

The fact-checking request alone received 11,626 input tokens.

Identify unnecessary context duplication and excessive retrieval payloads.

Optimize where justified through measurements.

Requirements:

- Preserve important evidence.
- Preserve citation accuracy.
- Preserve moderator instructions.
- Preserve unresolved contradictions.
- Avoid truncating structured metadata.
- Avoid unnecessary additional LLM calls.
- Report before-and-after token consumption on comparable fixtures.

Do not optimize exclusively for lower cost at the expense of debate quality.

## 14. Evaluation framework for debate quality

Introduce a lightweight, reproducible evaluation framework.

Evaluate the application, not the political parties.

Suggested dimensions:

- Relevance to the moderator's question.
- Documentary fidelity.
- Citation correctness.
- Argumentative depth.
- Naturalness.
- Responsiveness to other participants.
- Contribution of new information.
- Appropriate uncertainty handling.
- Empirical evidence quality.
- Verification accuracy.
- Token efficiency.
- Operational reliability.

Use a combination of:

- Deterministic checks.
- Annotated documentary fixtures.
- Scripted FakeLLM scenarios.
- Human-readable evaluation reports.

Do not rely exclusively on an LLM evaluating its own outputs.

Do not introduce political rankings or automated voting recommendations.

Do not fabricate quality improvements that have not been measured.

## 15. Testing requirements

Add focused regression tests covering:

- Improved spokesperson prompt construction.
- Separation between documented positions and interpretations.
- Direct responses to moderator questions.
- Irrelevant retrieval filtering.
- Table-of-contents filtering.
- Corrupted PDF text.
- Spanish character normalization.
- Citation reference mapping.
- Neutral search query generation.
- Source type handling.
- Duplicate factual claims.
- Verification evidence integrity.
- Repetitive exchanges.
- Challenge resolution.
- Terminal challenge states.
- Failed versus cancelled requests.
- Historical compatibility.
- Existing budget protections.

Run the complete backend and frontend test suites.

Run all existing formatting, linting, type-checking and build checks.

Use FakeLLM and fake search providers for automated tests.

Do not execute real paid LLM or search requests without explicit authorization.

Prepare a manual acceptance scenario that reproduces the original healthcare debate after the improvements.

## 16. Development workflow

Create a dedicated branch:

`feat/phase-6-1-debate-quality`

Follow the existing project workflow.

For each task:

1. Investigate the observed symptom.
2. Establish the root cause.
3. Define measurable acceptance criteria.
4. Add regression tests.
5. Implement the smallest reliable correction.
6. Run the relevant checks.
7. Document the results.
8. Create a descriptive commit.

Preserve the existing technology stack and architectural conventions.

Preserve coding conventions:

- Python with two-space indentation.
- Prefer single quotes.
- Explicit type annotations.
- Maximum 80 characters per line.
- Code and technical documentation in English.
- User interface and LLM prompts in Spanish.

Do not bypass filesystem or security restrictions.

If `.env.example` cannot be modified, provide the exact manual changes.

Do not push, merge or rewrite Git history without authorization.

## 17. Priorities

Implement improvements in this order:

### Priority 1 — Debate quality

- Spokesperson naturalness.
- Argumentative depth.
- Direct answers.
- Documentary retrieval quality.

### Priority 2 — Evidence quality

- PDF extraction and normalization.
- Web search quality.
- Fact-checking.
- Claim deduplication.

### Priority 3 — Debate reliability

- Repetition and progression.
- Challenge lifecycle.
- Citation presentation.
- Failed and cancelled request diagnostics.

### Priority 4 — Efficiency and evaluation

- Token optimization.
- Reproducible quality benchmarks.
- Manual acceptance scenarios.

Adapt the implementation order when investigation reveals technical dependencies.

## 18. Final report

Provide a comprehensive report containing:

1. Root cause of each observed problem.
2. Implemented corrections.
3. Files and modules modified.
4. Before-and-after spokesperson prompt examples.
5. Retrieval benchmark results.
6. PDF extraction improvements.
7. Web search strategy improvements.
8. Fact-checking and deduplication changes.
9. Challenge lifecycle corrections.
10. Explanation of failed or cancelled requests.
11. Token consumption comparison.
12. Automated test results.
13. Database migrations, if any.
14. Configuration changes.
15. Commits created.
16. Known limitations.
17. Features requiring real-provider validation.
18. Recommended manual acceptance tests.

For each original observation, explicitly indicate whether it was:

- Confirmed and corrected.
- Confirmed but not corrected.
- Expected behavior.
- Not reproducible.
- Pending real-provider validation.

Distinguish measured improvements from expected improvements.

Stop after completing Phase 6.1. Do not start another development phase without explicit authorization.
