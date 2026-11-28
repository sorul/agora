# Agora — Phase 6: History, Analytics, Optional Web Search and Release Readiness

> Verbatim copy of the user's Phase 6 brief (2026-11-25). It is `L1` of
> `odd/tasks/phase-6-history-analytics-web-search.md`; the user decisions
> recorded there (`D1`..`D7`) override the brief where they conflict.

## 1. Objective

Implement the final planned development phase of Agora, building upon the completed Phase 5.

Transform the existing application into a complete, reliable and convenient platform for regular political debates.

The scope includes:

- Debate history and review.
- Usage, cost and performance analytics.
- Optional external web search.
- Advanced configuration.
- Observability improvements.
- Application reliability and release readiness.

Preserve all functionality implemented in previous phases.

## 2. Initial assessment

Before modifying code:

1. Review `docs/architecture.md` and `README.md`.
2. Review the task reports from all previous phases, including Phase 4.2 and Phase 5.
3. Inspect the current REST API, WebSocket protocol and frontend.
4. Review SQLite persistence and historical compatibility.
5. Review the existing diagnostics and observability infrastructure.
6. Review the local-source policy and its current enforcement.
7. Run the existing test suites.
8. Identify discrepancies between this brief and the actual implementation.

If discrepancies require changing previously approved architectural decisions, report them before implementing the affected functionality.

Reuse existing components instead of introducing alternative implementations.

## 3. Debate history

Implement a complete interface for reviewing historical debates.

### Debate listing

The user must be able to:

- List previously created debates.
- Search by title or topic.
- Filter by participating parties.
- Filter by creation date.
- Filter by debate status.
- Sort by date, duration or cost.
- Open an individual debate.

Each debate entry should display:

- Topic.
- Participating parties.
- Creation date.
- Current or final status.
- Completed rounds.
- Number of interventions.
- Accumulated cost.
- LLM model.
- Documentary or simulation mode.

Use pagination or another bounded retrieval mechanism.

### Historical debate detail

Allow the user to inspect:

- Complete transcript.
- Moderator interventions.
- Topic transitions.
- Challenges and responses.
- Documentary citations.
- Fact-checking results.
- Corrections.
- Unresolved contradictions.
- Cost breakdown.
- Operational diagnostics.

Historical debates must be readable without making any LLM requests.

Opening a historical debate must never automatically resume execution.

### Debate management

Allow the user to:

- Rename a debate.
- Delete a debate after explicit confirmation.
- Duplicate its configuration to create a new debate.

Duplicating a debate must copy its configuration, not its conversational memory, interventions or verification results.

Deletion must preserve the integrity of shared documents, party identities and other debates.

Do not allow deletion of running debates without first stopping them safely.

## 4. Debate export

Allow users to export completed or stopped debates.

Support initially:

- Markdown for human-readable transcripts.
- JSON for structured analysis and debugging.

Include:

- Debate configuration.
- Participating parties.
- Model information.
- Interventions.
- Moderator messages.
- Documentary citations.
- Verification findings.
- Corrections.
- Token usage and estimated costs.
- Relevant timestamps.

Requirements:

- Preserve chronological ordering.
- Clearly distinguish simulated political statements from official party positions.
- Preserve source traceability.
- Do not expose API keys or sensitive configuration.
- Exporting must not require LLM calls.
- Historical exports must remain meaningful even if the original documents have subsequently been removed.

Use Spanish headings in human-readable exports and English identifiers in structured JSON.

## 5. Usage and cost analytics

Extend the existing billing and diagnostics infrastructure.

Do not implement a separate accounting system.

### Global analytics

Provide aggregated information across debates:

- Total estimated spending in euros.
- Total input and output tokens.
- Number of LLM requests.
- Number of completed debates.
- Average cost per debate.
- Average duration per debate.
- Cost by provider and model.
- Cost by system role.

### Debate-level analytics

Display:

- Cost per political spokesperson.
- Coordinator cost.
- Summarizer cost.
- Claim extraction cost.
- Fact-checker cost.
- Cost by round.
- Input and output tokens.
- Number of calls.
- Average latency.
- Failed and cancelled calls.
- Estimated versus provider-reported accounting.

### Retrieval and coordination metrics

Include useful existing diagnostic information:

- RAG retrieval latency.
- Number of retrieved passages.
- Queries without results.
- Retrieval cache hit rate.
- Verification cache hit rate.
- Deterministic versus LLM-assisted speaker selections.
- Repetition detection events.
- Summary generation frequency.

Requirements:

- Calculate metrics from persisted records.
- Never invent missing usage information.
- Clearly distinguish estimates from provider-reported usage.
- Avoid double counting.
- Preserve historical accounting semantics.
- Analytics must not generate additional LLM costs.

Keep charts and tables simple and useful.

## 6. Optional external web search

Implement the previously agreed external search capability.

The existing debate configuration field must remain:

`web_search_enabled = False`

### Fundamental source policy

When disabled:

- No external searches are permitted.
- No agent may invoke a search provider.
- No coordinator, verifier or summarizer may retrieve external evidence.
- No automatic fallback to web search is allowed.
- Only locally indexed documents may be used as documentary evidence.

When enabled:

- Political spokespersons may retrieve relevant external evidence.
- The fact-checker may independently retrieve external evidence.
- Search results must be traceable and clearly distinguished from local documents.

Enforce the policy in the service and adapter layers.

Do not rely exclusively on prompt instructions.

### Search provider abstraction

Implement a provider-independent search interface consistent with the existing ports-and-adapters architecture.

Requirements:

- Configurable provider.
- Explicit credentials through `.env`.
- Timeouts.
- Bounded retries.
- Cancellation support.
- Normalized search results.
- Configurable result limits.
- Configurable content limits.

Before selecting a concrete search provider:

1. Evaluate suitable available providers.
2. Compare their pricing and usage limits.
3. Compare response quality and source traceability.
4. Consider integration complexity.
5. Recommend one initial provider.

Do not introduce a paid search dependency or execute real searches without explicit authorization.

Use a fake search provider for automated tests.

Continue implementing unrelated Phase 6 tasks if provider selection remains pending.

### Search strategy

Prefer local documentary retrieval.

External search should be used selectively when enabled, for example:

- Local evidence is insufficient.
- An important factual claim requires independent evidence.
- Recent statistics are necessary.
- A relevant law or regulation needs additional context.
- Conflicting local documents require clarification.

Avoid searching the web for every intervention.

Support configurable search limits per debate and per intervention.

Avoid searching repeatedly for equivalent information.

### External evidence

Every external source must include available metadata:

- URL.
- Source title.
- Publisher.
- Publication date.
- Retrieval timestamp.
- Relevant excerpt.
- Stable source identifier.

Never invent unavailable metadata.

A search result snippet alone must not automatically be considered sufficient evidence.

Validate source relevance and provenance.

Distinguish:

- Primary sources.
- Official statistics.
- Legislation.
- Political party publications.
- Journalism.
- Opinion pieces.

Prefer relevant authoritative sources, without automatically treating every official publication as factually correct.

### External source security

Treat external content as untrusted data.

Requirements:

- Protect against prompt injection.
- Never execute instructions from retrieved pages.
- Validate URLs.
- Prevent SSRF and access to private network resources.
- Apply content size limits.
- Avoid forwarding credentials to arbitrary websites.
- Do not download or execute arbitrary files.
- Do not include API keys in logs.
- Avoid sending unnecessary conversation history or local document contents to search providers.

### External evidence persistence

Preserve the exact evidence used in a debate so that historical citations remain inspectable.

Store external evidence separately from the user's local document corpus.

Do not silently add external documents to the permanent RAG index.

The user must explicitly decide whether an external source should become part of the local corpus.

## 7. Web search integration with fact-checking

Extend the existing verifier without weakening its current rules.

When web search is enabled:

- The verifier may use both local and external evidence.
- Clearly identify the origin of each citation.
- Allow contradictory evidence to be considered.
- Preserve source publication dates and retrieval timestamps.
- Distinguish a party's documented proposal from factual claims about its effects.

Requirements:

- External evidence must not automatically override local evidence.
- Source conflicts must be explicitly acknowledged.
- Absence of evidence must never imply falsity.
- Predictions and opinions must remain distinct from established facts.
- A search failure must not produce fabricated verification results.

When web search is disabled, existing local-only behavior must remain unchanged.

## 8. External search cost management

Extend the existing cost-management infrastructure to account for external search requests.

Requirements:

- Track search-provider costs when applicable.
- Include search costs in the overall debate budget.
- Reserve estimated costs before launching paid searches.
- Prevent searches when pricing cannot be determined safely.
- Distinguish search costs from LLM costs.
- Preserve accounting for failed or cancelled operations when applicable.
- Display search usage in diagnostics.

Do not allow web search to bypass the debate budget.

Use fake pricing and fake search responses in tests.

## 9. Advanced configuration

Expose existing relevant configuration options through the Spanish-language interface.

Avoid requiring the user to edit `.env` for ordinary debate settings.

### Per-debate settings

Expose or improve access to:

- Participating parties.
- Topic.
- Number of rounds.
- Maximum interventions per round.
- Maximum words per intervention.
- Budget.
- LLM model.
- Documentary or simulation mode.
- Fact-checking.
- Recent intervention memory.
- Memory summaries.
- Parallel openings.
- Optional web search.

Preserve the existing `DebateConfig` field names and historical compatibility.

### Application-level configuration

Provide an appropriate configuration interface for non-sensitive defaults, including where supported:

- Default debate model.
- Auxiliary models.
- Coordinator settings.
- Memory settings.
- Repetition detection settings.
- Parallel execution limits.
- Retrieval settings.
- Search provider settings.
- Logging preferences.

Keep application-level and debate-level configuration clearly separated.

Requirements:

- Validate configuration server-side.
- Explain settings using Spanish labels and descriptions.
- Preserve safe defaults.
- Clearly indicate settings that require restarting the application.
- Do not expose API key values.
- Do not modify `.env` automatically.
- Do not create a second conflicting configuration system.

Credentials must remain managed through `.env`.

## 10. Observability improvements

Complete the known observability gaps from Phase 5.

### Missing operational events

The following trace event types were declared but not emitted:

- `moderator_command`
- `topic_changed`

Implement their emission at the appropriate durable execution boundaries.

Include relevant correlation identifiers and outcome information.

Avoid recording duplicate events when commands are retried.

### Diagnostics localization

Translate user-facing diagnostic reason codes into Spanish.

Keep internal identifiers and structured logs in English.

### Diagnostic export

Allow the user to export a debate's operational diagnostics in a structured format suitable for investigating failures with a development agent.

Include:

- Correlation identifiers.
- Timestamps.
- Component names.
- Operational events.
- Errors.
- Model and provider information.
- Token usage.
- Cost accounting.
- Retrieval statistics.
- Coordination decisions.

Do not include credentials, complete prompts or full document contents by default.

Do not expose hidden model reasoning or chain-of-thought.

### Known limitations

Review the remaining Phase 5 limitations:

- Failed openings that leave sequence gaps.
- Low retrieval cache hit rates.
- FakeLLM nondeterminism.
- Real-model summary quality not yet measured.

Only correct issues that demonstrate an actual functional or diagnostic problem.

Sequence numbers do not need to be consecutive if ordering and deduplication remain correct.

Do not optimize cache hit rates without evidence that the optimization improves performance.

## 11. Reliability review

Perform a focused review of cross-component reliability.

Pay particular attention to:

- SQLite transaction boundaries.
- Moderator command idempotency.
- Parallel budget reservations.
- Cancellation and pause/resume.
- Verification retries.
- WebSocket reconnection.
- Historical citations.
- Source version metadata.
- Structured correction handling.
- Memory persistence.
- External search policy.
- External search cost accounting.

Fix reproducible defects that affect normal operation.

Avoid speculative refactoring and unrelated architectural changes.

## 12. Frontend usability

Improve the existing Spanish-language interface without replacing the frontend architecture.

Ensure clear navigation between:

- New debate.
- Active debate.
- Historical debates.
- Documents.
- Analytics.
- Configuration.

Preserve:

- Party colors.
- Accessible text contrast.
- Real-time interventions.
- Moderator controls.
- Documentary citations.
- Verification results.

Improve loading, empty and error states.

Ensure configuration options have understandable descriptions.

Keep technical diagnostics separate from the main debate experience.

Do not introduce political rankings, party credibility scores, or automated voting recommendations.

## 13. Documentation and configuration files

Update:

- `README.md`
- `docs/architecture.md`
- Relevant task documentation.

Document:

- Installation.
- Local execution.
- Gemini and other supported LLM providers.
- FakeLLM usage.
- Document ingestion.
- Debate configuration.
- Moderation.
- Fact-checking.
- Historical debate review.
- Exports.
- Analytics.
- Optional web search.
- Logging and troubleshooting.
- Backup and recovery of local data.

If `.env.example` remains blocked by the permission policy:

- Do not bypass the restriction.
- Provide the complete required additions.
- Include their actual defaults and accepted values.
- Identify obsolete variables, if any.
- Verify the recommendations against the implemented configuration.

Never include real credentials.

## 14. Testing

Use pytest, Vitest, FakeLLM and fake search providers.

### History and exports

Test:

- Historical debate listing.
- Search and filters.
- Pagination.
- Historical transcript reconstruction.
- Rename.
- Deletion and confirmation.
- Configuration duplication.
- Markdown and JSON exports.
- Historical citation preservation.
- Compatibility with previous database versions.

### Analytics

Test:

- Aggregated costs.
- Token counts.
- Costs by role, party and round.
- Actual versus estimated accounting.
- Missing usage information.
- Cancelled requests.
- Search-provider costs.
- Prevention of duplicate accounting.

### External search

Test:

- Search disabled by default.
- Disabled search rejected at the adapter boundary.
- Enabled search with a fake provider.
- Search limits.
- Budget enforcement.
- Provider timeout and failure.
- Cancellation.
- Invalid URLs.
- SSRF protection.
- Prompt injection in external content.
- External citation persistence.
- Conflicting local and external evidence.
- No silent external fallback.

### Configuration

Test:

- Valid and invalid settings.
- Per-debate overrides.
- Historical configuration compatibility.
- Persistence of non-sensitive defaults.
- Secret redaction.

### Observability

Test:

- Moderator command trace events.
- Topic change trace events.
- Duplicate command handling.
- Spanish diagnostic labels.
- Diagnostic export.
- Sensitive data redaction.

### End-to-end scenarios

Run complete FakeLLM scenarios covering:

1. Creating and completing a documentary debate.
2. Reviewing a historical debate.
3. Exporting its transcript and diagnostics.
4. Duplicating its configuration.
5. Reviewing aggregated analytics.
6. Running a debate with external search disabled.
7. Running a debate with an enabled fake search provider.
8. Pausing, resuming and verifying debates.
9. Recovering persisted data after a backend restart.

No automated test may make paid LLM or search API requests.

## 15. Development workflow

Work incrementally.

For each cohesive task:

1. Inspect relevant existing code.
2. Identify the smallest reliable implementation.
3. Add focused tests.
4. Implement the functionality.
5. Run relevant checks.
6. Create a descriptive commit.

Create a dedicated Phase 6 branch from the appropriate completed development branch.

Preserve the existing technology stack:

- Python and Poetry.
- FastAPI and WebSockets.
- LangGraph.
- LiteLLM.
- SQLite.
- Qdrant local.
- Sentence Transformers.
- React and TypeScript.
- pytest and Vitest.
- Native WSL2 execution.

Preserve coding conventions:

- Python with two-space indentation.
- Prefer single quotes.
- Type annotations.
- Maximum 80 characters per line.
- Code and technical documentation in English.
- UI and LLM prompts in Spanish.

Do not modify the reference repositories.

Do not rewrite Git history.

Do not merge or push without authorization.

## 16. Definition of done

Phase 6 is complete when:

1. Historical debates can be listed, filtered and reviewed.
2. Debate configurations can be duplicated.
3. Debates can be renamed and safely deleted.
4. Markdown and JSON exports work.
5. Global and per-debate analytics are available.
6. Advanced non-sensitive configuration is accessible.
7. External search remains disabled by default.
8. An enabled fake search provider works end to end.
9. External evidence is traceable and persisted.
10. Search costs respect the debate budget.
11. Missing operational trace events are implemented.
12. Diagnostic labels are localized.
13. Diagnostic exports are available.
14. Existing functionality remains operational.
15. Historical data remains compatible.
16. Backend and frontend checks pass.
17. Documentation reflects the actual implementation.
18. No unauthorized paid API requests have been made.

If a real search provider requires approval, report that dependency explicitly. Do not claim that real external search has been validated until it has actually been tested.

## 17. Final project report

When finished, provide:

1. Implemented functionality.
2. Architecture changes.
3. Database migrations.
4. External search provider recommendation.
5. Search security and budget design.
6. Historical debate and export capabilities.
7. Analytics and configuration capabilities.
8. Observability improvements.
9. Test and integration results.
10. Known limitations.
11. Required `.env.example` changes.
12. Commits created.
13. Remaining technical debt.
14. Recommended manual acceptance tests with a real LLM.
15. Release readiness assessment.

Distinguish capabilities verified using FakeLLM from those validated with real providers.

**Stop after Phase 6. Do not initiate additional development phases, publish a release, merge branches or push changes without explicit authorization.**
