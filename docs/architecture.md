# Agora architecture (Phase 6)

Agora is a local, multi-agent platform where simulated spokespeople of
Spanish political parties debate. Phase 1 delivers a minimal but complete
debate: 2+ participants, deterministic dynamic turns, token
streaming over WebSocket, SQLite persistence, a stop control and a
mandatory budget guard. Everything runs with `FakeLLM` and no API keys.

Phase 1.1 is a stabilization pass, with no new features:

| Fix | Where to read |
|-----|---------------|
| Every LLM call is recorded, also when cancelled or cut by a crash | [Call ledger](#call-ledger-and-accounting-statuses) |
| Interventions never exceed the word limit | [Word limit](#word-limit) |
| `seq` survives restarts | [Durable event ordering](#durable-event-ordering) |
| A crash leaves debates `interrupted`, not `running` | [Startup recovery](#startup-recovery) |
| The UI reconnects on its own and classifies errors | [Frontend](#frontend) |

Phase 2 grounds debates in a local document corpus:

| Feature | Where to read |
|---------|---------------|
| Ingestion: extraction, chunking, local embeddings, Qdrant | [Knowledge](#knowledge-local-rag) |
| Retrieval and the score threshold | [Retrieval](#retrieval) |
| Documentary speak node and citation validation | [Grounded debates](#grounded-debates) |
| Embedding model choice and resources | [Embedding model](#embedding-model) |

Phase 2.1 switches to seven real Spanish parties:

| Feature | Where to read |
|---------|---------------|
| Catalog, colors, migration 7, handles | [Personas catalog](#personas-catalog) |
| Political-accuracy prompt rules | [Political accuracy](#political-accuracy) |
| Colors and contrast in the UI | [Party identity in the UI](#party-identity-in-the-ui) |

Phase 3 adds an independent fact-checker that runs after every round of
a documentary debate:

| Feature | Where to read |
|---------|---------------|
| Claim kinds, verdicts, pipeline, cache, attribution rules | [Fact-checking](#fact-checking) |
| `fact_check` graph node and round verification outcomes | [Orchestration](#orchestration) |
| Feedback to participants in the next round | [Feedback to participants](#feedback-to-participants) |
| Migration 8, `verifications` in the REST detail, `round.verified` | [Migrations](#migrations), [HTTP API](#http-api), [WebSocket protocol](#websocket-protocol-wsdebatesid) |
| Citation validation vs. factual verification | [Factual integrity](#factual-integrity) |
| Verification panel in the UI | [Frontend](#frontend) |

Phase 3.1 makes verification reliable and adds document dates and
versions:

| Feature | Where to read |
|---------|---------------|
| A failed verification pauses the debate (`awaiting_verification`); the moderator retries or skips it | [Verification decisions](#verification-decisions) |
| Attempts, timeout and cost per attempt | [Attempts and cost](#attempts-and-cost) |
| Cumulative feedback until a claim is explicitly corrected (a metadata block since Phase 4.1) | [Feedback to participants](#feedback-to-participants) |
| Publication date, effective date, version and source of documents | [Document dates and versions](#document-dates-and-versions) |
| Temporal rules and flags in the verifier | [Temporal rules](#temporal-rules) |
| Migrations 9–11, new REST/WS fields and messages | [Migrations](#migrations), [HTTP API](#http-api), [WebSocket protocol](#websocket-protocol-wsdebatesid) |
| Decision controls, pending contradictions, document metadata in the UI | [Frontend](#frontend) |

Phase 4 gives the human moderator control over a live debate:

| Feature | Where to read |
|---------|---------------|
| One explicit status transition table, `pausing` status | [Debate lifecycle](#debate-lifecycle) |
| Pause / resume, also mid-round and after a crash; why not LangGraph `interrupt()` | [Pause and resume](#pause-and-resume) |
| Command ids, dedupe, acks, ordering, stale commands | [Moderator command protocol](#moderator-command-protocol) |
| Moderator messages (to all or one party), directed turns, topic changes | [Moderator messages and topic changes](#moderator-messages-and-topic-changes) |
| Raising (or lowering) the budget of a debate | [Budget changes](#budget-changes) |
| Corrections in plain words, no visible markers (structured since Phase 4.1) | [Structured corrections](#structured-corrections) |
| Dates and versions in the speakers' evidence | [Document metadata in speaker passages](#document-metadata-in-speaker-passages) |
| Migrations 12–15, new REST/WS fields and events | [Migrations](#migrations), [HTTP API](#http-api), [WebSocket protocol](#websocket-protocol-wsdebatesid) |
| Moderator panel, pending commands, transcript display | [Moderator controls](#moderator-controls) |

Phase 4.1 makes moderation reliable and the stored data consistent (no
new features):

| Fix | Where to read |
|-----|---------------|
| A turn and its corrections commit together, or neither does | [Transactions and crash consistency](#transactions-and-crash-consistency) |
| A command's effect and its dedupe record can never disagree, also across disconnects and restarts | [Durable commands](#durable-commands) |
| Every directed question ends `answered`, `cancelled` or `unanswerable` (a debate has no turn limit, so none is refused when asked) | [Directed questions](#directed-questions) |
| Corrections declared in a trailing metadata block, not by fixed Spanish wording | [Structured corrections](#structured-corrections) |
| Migrations 16–17, `directed_questions`, `question.updated`, new rejection codes | [Migrations](#migrations), [HTTP API](#http-api), [WebSocket protocol](#websocket-protocol-wsdebatesid) |
| `AGORA_MAX_BUDGET_EUR` in `.env.example` | [Settings](#settings), [`.env.example`](#envexample) |

Phase 4.2 fixes two problems seen with a real provider (Gemini): a party
never retrieving its own programme, and reasoning models truncating
turns and the verifier's JSON:

| Change | Where to read |
|--------|---------------|
| A share of each turn's passages (and of its character budget) is reserved for the speaker's party | [Retrieval](#retrieval) |
| Each debate picks a model from a curated catalog; the server enforces its word range | [Model catalog](#model-catalog) |
| `max_tokens`, reasoning effort and fact-check budgets derived from the model profile | [Token derivation](#token-derivation) |
| A cut verifier reply is detected and retried once with more room | [Truncated output](#truncated-output) |
| `GET /api/models`, `config.model`, Spanish 422 messages | [HTTP API](#http-api) |
| `AGORA_RETRIEVAL_OWN_PARTY_SHARE`, catalog per backend | [Settings](#settings) |

Phase 5 makes debates more natural and efficient while keeping human
moderation, documentary grounding and verification first. Every new
decision stays deterministic first; an LLM is asked only where a
semantic choice adds value, through `MeteredLLMClient` and the budget
guard, and any failure falls back to the deterministic path:

| Feature | Where to read |
|---------|---------------|
| Structured JSON logs, correlation ids, diagnostic trace table | [Observability](#observability), [Diagnostic trace](#diagnostic-trace) |
| Per-call LLM diagnostics, role models, usage per agent and purpose | [LLM call diagnostics](#llm-call-diagnostics), [Attribution, role models and usage statistics](#attribution-role-models-and-usage-statistics) |
| Direct challenges, questions, clarifications and reply requests between parties | [Direct challenges](#direct-challenges) |
| Hybrid coordinator: the model breaks real balance ties only | [Hybrid coordinator](#hybrid-coordinator) |
| Hybrid memory: last N turns in full plus an incremental structured summary | [Hybrid memory](#hybrid-memory) |
| Parallel round-1 openings with an aggregate budget hold | [Parallel openings](#parallel-openings) |
| Repetition and circular-exchange detection (no LLM call) | [Repetition and circularity](#repetition-and-circularity) |
| Retrieval cache, claim-extraction cache, bounded contexts | [Token and cost optimizations](#token-and-cost-optimizations), [RAG and verification diagnostics](#rag-and-verification-diagnostics) |
| `GET /api/debates/{id}/diagnostics`, `repetition_flags` on interventions | [Moderator diagnostics](#moderator-diagnostics) |
| Challenge chips, pending replies, repetition badges, diagnostics panel | [Direct challenges, repetition and diagnostics (Phase 5)](#direct-challenges-repetition-and-diagnostics-phase-5) |
| Migrations 18–23; pre-Phase-5 data and checkpoints stay readable | [Migrations](#migrations) |
| New `AGORA_*` settings | [Settings](#settings) |

End-to-end coverage: `tests/integration/test_phase5_dynamics.py` (one
documentary debate through every feature, the diagnostics/ledger
agreement, a migration-17 database upgraded and resumed) and
`tests/orchestration/test_phase5_e2e.py` (circular exchange on a full
run, repetition state rebuilt on resume and restart, moderator controls
over the Phase 5 features).

Phase 6 adds debate history, exports, analytics, application settings
and optional web search, and removes simulation mode (every debate is
documentary):

| Feature | Where to read |
|---------|---------------|
| Simulation mode removed: every debate needs indexed documents | [Grounded debates](#grounded-debates) |
| Debate titles, history listing, rename, confirmed delete, duplicate | [Debate history](#debate-history) |
| Read-only historical detail (no LLM call, never resumed) | [Historical detail](#historical-detail) |
| Markdown and JSON exports; citation metadata snapshots | [Export](#export) |
| Global and per-debate usage and cost analytics | [Usage and cost analytics](#usage-and-cost-analytics) |
| Application settings page (non-sensitive overrides; `.env` wins) | [Application settings](#application-settings) |
| Optional web search: port, fake provider, URL guard, sanitization, limits, budget | [Web search](#web-search) |
| Web evidence for spokespersons and the fact-checker; explicit promotion to the corpus | [Web search in debates](#web-search-in-debates), [Promoting an external source](#promoting-an-external-source) |
| `moderator_command` and `topic_changed` trace events; diagnostic export | [Diagnostic trace](#diagnostic-trace), [Diagnostic export](#diagnostic-export) |
| Six-section navigation, history, analytics and settings views | [Navigation, history, analytics and settings (Phase 6)](#navigation-history-analytics-and-settings-phase-6) |
| Migrations 24–29 | [Migrations](#migrations) |
| What is still missing or unmeasured | [Phase 6 known limitations](#phase-6-known-limitations) |

End-to-end coverage (FakeLLM and the fake search provider):
`tests/integration/test_phase6_history.py` (history, rename, duplicate,
exports, analytics against the ledger, restart) and
`tests/integration/test_phase6_web_search.py` (web search off and on,
pause and resume, records recovered after a restart).

## Quick path

| Goal | Command |
|------|---------|
| Install backend | `poetry install` |
| Run backend | `poetry run uvicorn --factory agora.api.app:create_app` |
| Health check | `curl http://127.0.0.1:8000/api/health` -> `{"status":"ok"}` |
| Install frontend | `cd frontend && npm install` |
| Run frontend | `npm run dev` (proxies `/api` and `/ws` to `127.0.0.1:8000`) |
| Run a debate | Open `http://localhost:5173`, pick 2+ parties, create |
| Backend checks | `poetry run pytest`, `poetry run ruff check .`, `poetry run ruff format --check .`, `poetry run mypy` |
| Frontend checks | `npm run typecheck`, `npm test`, `npm run build`, `npm run lint` |

The root `README.md` has the full local run guide, including a
curl + WebSocket path without the UI.

## How a debate runs

```text
POST /api/debates ──> debate stored as `created`
WS /ws/debates/{id} ──> snapshot; client sends {"type":"start"}
DebateRunner task ──> graph: select_speaker -> speak -> ... -> end_round
                              -> fact_check -> next round
                                 (failed -> awaiting_verification)
  speak ──> MeteredLLMClient (budget check) ──> FakeLLM | LiteLLM (stream)
  every step ──> EventBus (seq) ──> every subscribed WebSocket
```

1. `DebateRunner.start` launches one asyncio task per debate; the task is
   independent of any WebSocket, so disconnecting never stops a debate.
2. The coordinator picks each speaker; the graph streams the turn through
   the metered client and persists the completed intervention.
3. Events are persisted first, published second. A reconnecting client
   rebuilds its view from a snapshot plus live events with a higher `seq`.

## Module map

The backend uses a screaming layout: top-level packages name features.

| Package | Role | Kind |
|---------|------|------|
| `agora.debate` | `Debate`, `DebateConfig`, `Intervention`, `Round`; repository port; errors; status transition table (`lifecycle`), `ModeratorCommand` (`commands`), moderator payloads and transcript rules (`moderation`), budget payload (`budget`), directed-question states (`questions`), direct challenges (`challenges`), memory summary schema (`summaries`), repetition flags (`repetition`), `UnitOfWork`, `DirectedQuestionRepository`, `ChallengeRepository`, `MemorySummaryRepository` and `RepetitionFlagRepository` ports | Domain + port |
| `agora.personas` | `Party` (with `color`), `Spokesperson`, `Participant`; the single real catalog + idempotent seeding | Domain |
| `agora.billing` | `TokenUsage`, `CostRecord`, pricing port, `BudgetGuard` (with batch holds), `MeteredLLMClient`, purposes and system agents (`attribution`), LiteLLM price adapter | Domain + application |
| `agora.llm` | `LLMClient` port, `FakeLLM` (with deterministic coordinator, summary and fact-check responders), LiteLLM adapter, model catalog and role models, composition factory | Port + adapters |
| `agora.orchestration.coordinator` | Pure, LLM-free turn coordinator, `@ACRONYM` mention parsing and intent classification, ambiguity detection for the hybrid coordinator (`ambiguity`) | Application |
| `agora.orchestration` | LangGraph graph, Spanish prompts, `EventBus`, `DebateRunner`, checkpointer, `ModeratorCommandService` (`commands`), turn memory (`memory`, `memory_keeper`, `summary`), correction metadata stream (`correction_stream`) and resolution (`corrections`), directed-question scheduling (`directed_questions`), challenge planning and events (`challenges`), hybrid coordinator call (`hybrid_coordinator`), parallel openings (`parallel_openings`), repetition detection (`repetition`), startup recovery (`recovery`) | Application |
| `agora.persistence.sqlite` | Connection, migrations, the `transaction` unit of work, debate/persona/round/cost/command/question/challenge/memory-summary/repetition-flag/trace repositories; Phase 6 analytics, external-source and settings repositories | Adapter |
| `agora.api` | FastAPI factory + lifespan, REST routes (diagnostics, analytics, exports, external sources and settings included), WebSocket route, schemas, read models (`queries`) | Inbound adapter |
| `agora.knowledge` | Documents, chunks, extraction, chunking, embedders, Qdrant index, ingestion/retrieval services, per-run retrieval cache (`cache`), source policy, `KnowledgeRuntime` | Domain + application + adapters |
| `agora.verification` | Claims, verdicts, round verifications; repository and document-lookup ports; `FactChecker` service, Spanish prompts, JSON schemas, `round_report` serializer | Domain + port + application |
| `agora.observability` | Structured JSON logging (queue, rotation, redaction, correlation ids), the fail-safe diagnostic `TraceRecorder` / `TraceEvent` and the diagnostic export (`diagnostic_export`) | Infrastructure |
| `agora.search` | Web search (Phase 6): `SearchProvider` port, disabled and fake providers, `ExternalSearchService` (policy, limits, dedup, retries, budget), URL guard (`urls`), sanitizer and untrusted-source rendering (`sanitize`), source classifier | Port + application + adapters |
| `agora.analytics` | Read-only usage, cost, retrieval and coordination analytics computed from persisted records (reader port) | Application + port |
| `agora.export` | Debate export document (`document`), Markdown renderer (`markdown`), read-model loading (`service`) | Application |
| `agora.settings_store` | Registry of non-sensitive settings, precedence and validation of the `app_settings` overrides | Application |
| `agora.config` | `Settings` (pydantic-settings, `AGORA_*`) | Composition |

Dependencies point inwards:

```text
api, persistence, llm adapters  ->  orchestration, billing  ->  ports  ->  domain
```

- Domain and ports never import FastAPI, aiosqlite, LangGraph or litellm.
- `agora.llm.factory` is the only place that builds LLM clients.
- litellm is imported only through `agora.llm.litellm_support`.
- `agora.knowledge.policy` is the only place that builds retrieval and
  ingestion services; torch and sentence-transformers load lazily.

## LLM access and cost

**Every LLM call goes through `MeteredLLMClient`.** It is the only client
orchestration receives; it wraps the inner `FakeLLM` or LiteLLM client.

| Step | Behaviour |
|------|-----------|
| Attribution | Requests must carry `debate_id`, `agent_id`, `purpose` metadata, or the call is refused. |
| Price lookup | Settings overrides, then `fake/*` models (configurable rate, default 0), then litellm's bundled price map. Unknown price -> refused (`pricing_unavailable`). |
| Pre-call guard | Worst case = counted prompt tokens + `max_tokens` output. Exceeding the remaining budget -> refused (`budget_exhausted`); the provider is never called. |
| Recording | Write-ahead call ledger: one row per call, updated in place (see below). |
| Currency | litellm prices are USD; converted with `AGORA_USD_TO_EUR_RATE`. Money is `Decimal` in EUR, sent as decimal strings. |
| Refusal effect | Debate becomes `paused` with the reason and a Spanish message. During a round verification: `awaiting_verification` instead (see [Orchestration](#orchestration)). |

The fact-checker uses the same metered client as the speakers, so its
calls count towards the debate budget and appear in the ledger:

| Field | Value |
|-------|-------|
| `agent_id` | `fact_checker` |
| `purpose` | `claim_extraction` (one batched call per round) or `fact_check` (one batched call per round, only when some claim needs it) |
| `round_number` | The verified round |
| Model | `AGORA_FACT_CHECK_MODEL`, else the debate's model |
| Temperature | `0.0` |
| Budgets / reasoning | Extraction and verification `max_tokens` and reasoning effort from that model's profile (see [Model catalog](#model-catalog)) |

The pre-call guard applies before each verification call: a refusal
records the round verification `paused` (error `budget`) and the debate
waits for the moderator's decision (`awaiting_verification`). A retry is
metered the same way, with the budget seeded from the ledger.

The LiteLLM adapter forces the local price map
(`LITELLM_LOCAL_MODEL_COST_MAP=True`, no network at import), silences
litellm logging, maps timeouts/auth/rate-limit/API errors to
`agora.llm.errors` with safe messages, and never logs credentials.
Word limits become `max_tokens` via `AGORA_WORDS_TO_TOKENS_FACTOR`, times
`AGORA_MAX_TOKENS_HEADROOM_FACTOR`, plus the model's reasoning headroom
(see [Word limit](#word-limit) and [Model catalog](#model-catalog)).
`LLMRequest.reasoning_effort` (`low`/`medium`/`high`) is sent to litellm
only when set; `FakeLLM` ignores it.

### Model catalog

Users never tune tokens or reasoning: each debate picks a model from a
curated catalog (`agora/llm/catalog.py`), and Agora derives the rest
from its `ModelProfile`.

| Profile | Label | Words (min-max, default) | Effort | Temp. | Reasoning headroom | Fact-check extraction / verification |
|---------|-------|--------------------------|--------|-------|--------------------|--------------------------------------|
| `fake/debate` | Simulado (sin coste) | 20-2000, 300 | none | settings | 0 | 1500 / 2000 |
| `gemini/gemini-flash-lite-latest` | Gemini Flash-Lite (económico) | 60-350, 180 | `low` | settings | 1024 | 2524 / 3024 |
| `gemini/gemini-flash-latest` | Gemini Flash (recomendado) | 60-400, 200 | `low` | settings | 1536 | 3036 / 3536 |
| `gemini/gemini-pro-latest` | Gemini Pro (máxima calidad) | 60-500, 250 | `low` | settings | 2048 | 3548 / 4048 |

- Offered models: backend `fake` -> only `fake/debate`; `litellm` -> the
  Gemini profiles. An `AGORA_DEFAULT_MODEL` the backend does not offer
  is listed first: with its catalog profile when it has one (e.g. a
  Gemini default with the `fake` backend keeps its 60-400 range, the
  same profile the runtime applies), else a synthesized profile (label
  = id, 20-2000 words, default 300, no effort, headroom 0, 1500 / 2000),
  so older setups work.
- Temperature ("settings"): no profile sets one, so the client applies
  `AGORA_LLM_TEMPERATURE` (Gemini accepts it with reasoning on). The
  fact-checker always sends `0.0`.
- Why these numbers: with gemini-flash-latest at its default reasoning a
  ~300-word turn used 1218-1481 completion tokens for ~600 tokens of
  text, and claim extraction used 1496/1500 tokens (truncated JSON).
  Profiles ask for `low` effort, shorter turns and a headroom on top.
- Speaker `max_tokens` = `ceil(words x 1.6 x 1.25)` + reasoning headroom
  (+ the metadata allowance when own claims are correctable). Every
  speaker uses the debate's model: `Spokesperson.model` is ignored.
- The resume precheck (`_ensure_budget`) uses the same model and formula.
- Fact-checker: the debate's profile, or the profile of
  `AGORA_FACT_CHECK_MODEL` when set (synthesized if outside the catalog).
- `DebateConfig.model` stores the model; `None` (configs before Phase
  4.2) resolves to `AGORA_DEFAULT_MODEL` at run time, and a stored model
  the backend no longer offers keeps its catalog or synthesized profile.
- Bigger budgets mean bigger worst-case reservations: with a small
  debate budget a real model pauses with `budget_exhausted` sooner.

### Token derivation

Nobody sets tokens by hand; the profile and two settings decide them.

| Call | `max_tokens` | Reasoning effort |
|------|--------------|------------------|
| Speaker turn | `ceil(words x AGORA_WORDS_TO_TOKENS_FACTOR x AGORA_MAX_TOKENS_HEADROOM_FACTOR)` + `reasoning_headroom_tokens` (+ the metadata allowance when own claims are correctable) | The profile's, sent only when set |
| Claim extraction | `fact_check_extraction_tokens` (1500 + headroom for Gemini) | The fact-check profile's |
| Verification | `fact_check_verification_tokens` (2000 + headroom for Gemini) | The fact-check profile's |
| Resume precheck | The speaker formula above, at the debate model's price | - |

Example: 200 words with Gemini Flash -> `ceil(200 x 1.6 x 1.25)` = 400
visible-text tokens + 1536 headroom = 1936.

### Truncated output

`LLMResponse.finish_reason` is normalized by the adapter: `stop`,
`length` (cut at `max_tokens`; litellm maps Gemini `MAX_TOKENS` to it,
streamed or not), another provider reason as given, or `None`.

| Reply | Outcome |
|-------|---------|
| Fact-check reply parses | Used as is |
| Unparseable and cut (`length`, or no reason with JSON still open) | Retried once in the same attempt with twice the budget (capped at 8192), an ordinary metered call under the budget guard |
| The retry is cut again, or the budget is already at the cap | Round `failed`, error `truncated_output: <stage>` |
| Unparseable, not cut (also the retry) | Round `failed`, error `invalid_output: <stage>`; no retry |
| Speaker turn cut by the provider | A warning log (debate, round, speaker, `max_tokens`) to tune headrooms; the turn is kept |

- The retry runs inside the attempt's wall-clock limit
  (`AGORA_FACT_CHECK_TIMEOUT_SECONDS`): a slow retry can still end the
  round as `timeout`. A pause or stop cuts it off like any verifier call
  (`paused` with `moderator_pause`, or `cancelled`), its ledger row
  `incomplete`.
- Both calls land in the ledger: a verified round after a cut shows two
  `claim_extraction` (or `fact_check`) rows.
- litellm turns unknown or missing provider reasons into `stop`, so the
  open-JSON heuristic mostly serves adapters that report no reason.

### Call ledger and accounting statuses

Before calling the provider, the metered client inserts one cost row
(unique `call_id`) with status `pending` and the worst-case estimate.
When the call ends, the same row is updated, so a call is never counted
twice.

| Status | When | Cost |
|--------|------|------|
| `pending` | Call in flight (or the process died during it) | Worst case |
| `actual` | Finished with provider usage | From usage |
| `estimated` | Finished without usage | Worst case |
| `incomplete` | Cancelled, error, timeout, early close or crash | Prompt tokens + output received so far (a crash keeps the worst case) |

- The final ledger write runs shielded, so a second cancellation cannot
  skip it; the cancellation is re-raised afterwards.
- Budget totals (`total_eur`, `remaining_eur`) count every status.
- Costs payloads (GET detail, snapshot, `cost.updated`) also carry
  `actual_eur` (confirmed), `estimated_eur` (`estimated` + `incomplete` +
  `pending`) and `has_incomplete`.
- Legacy rows: flag `estimated` -> `estimated`, otherwise `actual`.
- `latency_ms` (migration 19): wall time of the provider call, set when
  the row is closed; `NULL` while pending and on older rows.

### Attribution, role models and usage statistics

Purposes (`agora.billing.attribution`): `intervention`,
`claim_extraction`, `fact_check`, `coordination` (hybrid coordinator)
and `summary` (memory summarizer). System agent ids: `fact_checker`,
`coordinator`, `summarizer`; every other `agent_id` is a participant.
The metered client does not reject unknown values; the sets only tell
system agents from participants in diagnostics.

Role models: `resolve_role_model(role, debate_model, settings)`
(`agora.llm.catalog`, roles `fact_check`, `coordinator`, `summary`,
`claim_extraction`) returns the profile of `AGORA_FACT_CHECK_MODEL`,
`AGORA_COORDINATOR_MODEL` or `AGORA_SUMMARY_MODEL` when set, else of the
debate's model, synthesized outside the catalog, so token budgets derive
from the model that really runs. `claim_extraction` (Phase 5 T8) uses
`AGORA_CLAIM_EXTRACTION_MODEL`, else the fact-check model, else the
debate's model: the extractor (a cheaper, structural task) can run on a
smaller model while the verifier keeps its own; its extraction token
budget comes from the extractor's profile.

`SqliteCostRepository.usage_stats(debate_id)` aggregates the ledger per
`(agent_id, purpose)`: calls, incomplete calls (`incomplete` +
`pending`), prompt/completion tokens, exact EUR cost, mean latency (rows
without latency ignored) and `system_agent`. Additive: `totals_by_agent`
and the cost payloads are unchanged.

`agora.api.queries.load_usage_diagnostics(conn, debate_id)` (Phase 5
T8; exposed by `GET /api/debates/{id}/diagnostics`, see
[Moderator diagnostics](#moderator-diagnostics)) returns a
`UsageDiagnostics`: `by_agent` (the `usage_stats` rows: tokens and cost
per role), `by_purpose` (totals over every agent), `summary` (the memory
summarizer's share, purpose `summary`) and `caches`
(`SqliteTraceRepository.cache_counters`: retrieval searches and
retrieval-cache hits, verification attempts, verification-cache hits and
claim-extraction cache hits, counted from the `retrieval` /
`verification` trace events; lost trace events are not counted).

### Word limit

| Layer | Behaviour |
|-------|-----------|
| Prevention | The prompt states the limit; `max_tokens` gets `AGORA_MAX_TOKENS_HEADROOM_FACTOR` (1.25) so the provider does not cut mid-word, plus the model profile's reasoning headroom. |
| Enforcement | `orchestration/word_limit.WordLimiter` filters deltas in the speak node. Words are Unicode `\S+`; punctuation stays attached. |
| On overflow | When word N+1 starts, the node stops, closes the stream (ledger `incomplete`, or `actual` if usage arrived) and marks the intervention `truncated`. |

Streamed text always equals persisted text. `FakeLLM(chunk_chars=n)`
emits fixed-size deltas that split words, for tests.

## Personas catalog

One catalog ships in `agora/personas/fixtures/real_parties.json`; the
app and the test suite both use it. It is seeded at startup and listed
by `GET /api/parties`, in file order (`catalog_order`). Extend it by
editing that file (see the README); there is no catalog setting.

| Rule | Behaviour |
|------|-----------|
| Validation | Unique party ids, handles and spokesperson ids; `color` required as `#RRGGBB`. |
| Seeding | Upsert only. Stored parties that are not in the catalog (legacy rows, e.g. the old fictional test parties) are never deleted, so historical debates keep their participants. |
| Active parties | Exactly the catalog parties. New debates and document uploads accept only them: `Partido no disponible: <id>` (stored legacy party) or `Partido desconocido: <id>` (422). |
| `is_fictional` | Column and field kept to read legacy rows; catalog parties are `false`. |
| Spokesperson | `portavoz-<party_id>`, `display_name` = party name, a form-only communication style (structure, tone), optional `model`. |
| Description | Neutral; the catalog never carries ideology or positions. |
| Color | Application-defined, not official branding. Legacy rows without one get the neutral `#6B7280` in the API. |

Mention handles are the party `acronym`, `^[A-Z][A-Z0-9]{1,9}$`:
`PSOE`, `PP`, `PODEMOS`, `FA`, `VOX`, `SALF`, `D21`. Mentions match
`(?<![\w@])@HANDLE(?!\w)`: case-sensitive whole tokens, so `@PP` never
matches inside `@PPX` or `correo@PP`.

Adding a party is adding one JSON entry; nothing else names a party.

## Turn coordinator

Pure functions over a JSON-serializable state. Rules run in priority
order; the first that returns a speaker wins.

| Rule | Picks |
|------|-------|
| `moderator_priority` | The party a pending moderator question is addressed to, if still eligible (see [directed turns](#moderator-messages-and-topic-changes)). |
| `pending_reply` | The target of the oldest pending challenge, question or clarification it may answer (see [Direct challenges](#direct-challenges)); without challenge tracking, the oldest party addressed with `@ACRONYM` this round. The reason name is kept for compatibility. |
| `reply_request` | The requester of the oldest honorable reply request. |
| `opening` | Round 1: every participant once, in configured order. |
| `balance` | Fewest turns this round, then least recently spoken, then order; a real tie may go to the [hybrid coordinator](#hybrid-coordinator) (`balance_llm`). |

Guard on every rule: no consecutive turns while an alternative exists.
There is no per-party or per-round turn limit: a round ends naturally
(below) or when the moderator ends it (`end_round`).

### Direct challenges

Every valid `@ACRONYM` mention in a completed party turn becomes one
`challenges` row (migration 20), written in the turn's own transaction
(resolutions first, then the new rows). Its intent is deterministic
(`classify_mentions`, from the mention's sentence, accents and case
ignored; no LLM call, nothing hidden in the visible text):

| Kind | Sentence cue | Resolved by |
|------|--------------|-------------|
| `reply_request` | `pido la palabra`, `solicito réplica`, `quiero replicar`, `turno de réplica`… (the requester is the *source*) | The requester's next turn |
| `clarification` | `aclare`, `aclárenos`, `precise`, `explique`, `explicar`… | The target's next turn |
| `question` | Ends with `?` or contains `¿` | The target's next turn |
| `challenge` | Anything else (default) | The target's next turn |

Rows link `source_intervention_id` and `target_intervention_id` (the
target's latest party turn before, `null` if it had not spoken). Unknown
acronyms and self mentions create nothing: they are logged and traced
(`challenge`, `invalid_target`). A target's turn answers the pending
entries of the oldest source plus those of every source it mentions;
the others stay pending. Statuses move once: `pending` → `answered`
(`resolved_by_intervention_id`, `resolved_round`), → `expired`
(`no_reply`, when round `round_number + AGORA_CHALLENGE_EXPIRY_ROUNDS`
starts, in a short transaction before `round.started`), → `dropped`
(`topic_changed`, every pending row, in the topic change's transaction;
kept simple on purpose: nothing is matched against the new topic), or
→ `expired` (`debate_finished`, every row still pending when the debate
reaches `finished`, in the status change's commit through
`expire_on_finish`, whatever path finished it; announced as
`challenge.resolved` after the final `debate.status`).

The graph reads the pending rows before every decision
(`CoordinatorState.challenges`, `challenge_tracking`), so they carry
across rounds, pauses and restarts; the replay rebuilds the anti-loop
count and the reply requests used from the rows each turn resolved.
Old checkpoints load: every new state field has a default. Guards:

- Anti-loop: after `AGORA_MAX_PAIR_EXCHANGES` consecutive turns that
  answered a challenge between the same two parties, `pending_reply`
  skips that pair and defers to the later rules; any other turn resets
  the count.
- Reply requests: honored at most once per round per requester, and
  only if it was targeted by a challenge (pending, or a mention this
  round) or has fewer turns than the round's average. A turn of the
  requester consumes its pending requests whichever rule chose it, so
  repeated requests never grant extra turns.
- The no-consecutive guard always applies; the moderator always wins. A round stays open while a
  challenge can be answered or a reply request honored.

The speaker's prompt lists up to three pending challenges addressed to
it (`@SIGLA`, kind, turn number) and the system prompt explains how to
challenge, ask, request a clarification or ask for the floor with
`@SIGLA`. Events `challenge.created` / `challenge.resolved`, the
`challenges` list in `intervention.completed`, and
`GET /api/debates/{id}/challenges` expose them; trace `challenge`
events record `created`, `resolved`, `expired` and `dropped`, and the
`speaker_selected` payload carries `pending_challenges` (counts by
kind).

A round ends with one of these reasons:

| Reason | When |
|--------|------|
| `all_spoke` | Everyone spoke and no reply is pending. |
| `no_eligible_speaker` | Nobody may speak (defensive: every participant is always eligible now). |
| `no_rule_matched` | Defensive fallback. |
| `moderator_ended` | The moderator sent `end_round`: the graph forces the decision (never chosen by `decide`). |

Debates have no `rounds` or `max_interventions_per_round` configuration
(removed; stored configs that still carry the keys load, the keys are
ignored): a round that keeps owing replies goes on until the moderator
ends it with `end_round`, and the debate ends only with `stop` (or
pauses on its budget). Rounds correspond to questions: closing one runs
its verification and the next one starts.

### Hybrid coordinator

The rule chain stays deterministic and decides every turn; an LLM may
only break a **real** tie (`coordinator.ambiguity`,
`orchestration.hybrid_coordinator`). It is not a rule appended to the
chain: such a rule would run exactly when nobody may speak. An ended
round (`no_rule_matched`, `no_eligible_speaker`, …) keeps ending
deterministically and never calls the LLM.

`explain(state)` returns the decision with the rule that chose it, the
rules that deferred before it and the eligible speakers (`decide` is
`explain(...).decision`). A turn is ambiguous only when:

1. the `balance` rule chose (moderator priority, challenges, reply
   requests and openings all deferred);
2. two or more candidates tie on turns this round (recency and order,
   balance's own tiebreaks, are not applied first). Candidates pass
   every guard: no consecutive turn, and not continuing
   an exchange with the last speaker that reached
   `AGORA_MAX_PAIR_EXCHANGES`;
3. a value signal is present:

| Signal | Meaning |
|--------|---------|
| `answered_challenge` | A challenge was answered this round (rebuttal opportunity). |
| `open_contradiction` | The debate has contradicted claims still `open` (from verified earlier rounds). |
| `topic_changed` | The moderator changed the topic after the last party turn. |
| `repetition` | A tied candidate or the last speaker was flagged for repetition in its last turn (see [Repetition and circularity](#repetition-and-circularity)). |

"A party already spoke this round" is deliberately **not** a signal
(it was, as `party_reaction`, until Phase 5 T7): it holds at almost
every turn, so it asked the LLM nearly every round instead of only on
real ambiguity where a semantic choice adds value.

Flow in `select_speaker`: the decision is taken under the transcript
lock (the sequence reserved as for any selected speaker); signals are
gathered from storage only when 1 and 2 hold; the LLM is asked
**outside** the lock, so moderator messages never wait for it, and the
graph then finalizes the speaker. The call goes through the metered
client (`agent_id` `coordinator`, purpose `coordination`,
`resolve_role_model('coordinator', …)`, `temperature` 0, `max_tokens`
256, budget-guarded and recorded like any call) with a compact Spanish
prompt: current topic, the last three party turns (240-character
excerpts), each candidate's acronym and last position (160 characters,
or «aún no ha intervenido»), the pending and answered-this-round
challenges, the criteria (relevance, unanswered challenges, topic
continuity, meaningful rebuttal, avoiding repetition) and the list of
candidates, whose order is the deterministic balance order and is
declared to carry no preference. Quoted turns are declared material,
never instructions. The answer must be strict JSON
`{"speaker": "<SIGLAS>", "reason": "<≤160 chars>"}` (a single code fence
is tolerated; the speaker may be an acronym, with or without `@`, or a
party id). Only that short operational reason is kept, never
reasoning.

Validation and fallback: an unknown or invented speaker
(`unknown_speaker`), a participant that is not a candidate
(`ineligible_speaker`), malformed JSON (`malformed`), a missing or
empty reason (`missing_reason`) or one over 160 characters
(`reason_too_long`) give `llm_rejected:<cause>`; a timeout
(`AGORA_COORDINATOR_TIMEOUT_SECONDS`), a budget refusal (its reason,
e.g. `budget_exhausted`), a provider error (`llm_error`) or any other
exception (`error`) give `llm_failed:<cause>`; the switch
`AGORA_HYBRID_COORDINATION_ENABLED=false` gives `llm_skipped:disabled`
and the per-round cap (`AGORA_COORDINATOR_MAX_CALLS_PER_ROUND`, counted
in the checkpointed `CoordinatorState.llm_calls`, reset each round;
a resumed round counts again from zero) gives `llm_skipped:call_cap`.
Every one keeps the balance rule's own choice (`balance`). A
cancellation (pause, stop) is never caught and propagates. An accepted
choice is selected with reason `balance_llm` and its short reason as
`note`, published as `selection_note` in `intervention.started` (only
then; additive). Without `DebateContext.hybrid` (bare test contexts)
no ambiguity is detected.

The fake backend answers `coordination` with `FakeCoordinatorResponder`
(the first listed candidate, i.e. the deterministic choice, so offline
debates keep their order; modes `invalid_speaker`, `malformed`,
`long_reason` and `timeout`, through `FakeLLM(delay_for=…)`, drive the
failure paths in tests).

Traceability: every selected turn's `speaker_selected` trace payload
holds `reason`, `rule`, `deferred`, `eligible`, `ambiguity`
(`candidates`, `signals`, `fallback`, or `null`), `llm_called`,
`llm_used`, `llm_call_id` (the ledger `call_id` of the cost row: the
coordinator sets `metadata['llm_call_id']`, which the metered client
adopts when it is a fresh 32-digit hex id), `llm_rejected` (`speaker`,
`cause`), `fallback_reason`, `note`, plus `sequence` and
`pending_challenges`; no new table. Every decision (an ended round too)
is logged as `coordinator.decision` with the same fields.
`SqliteTraceRepository.list_coordinator_decisions(debate_id, limit=)`
lists them (with `limit`, only the latest) for diagnostics.

### Repetition and circularity

`orchestration.repetition` checks every persisted party turn (the
sequential path and each parallel opening) with **no LLM call**:
deterministic lexical signals plus the cosine of the *local* embedder
(the knowledge runtime's, via `RetrievalService.embed_passages`, whose
runtime is already in use; without a knowledge runtime the check keeps
to the lexical signals, so it never loads a model by itself). Each intervention is embedded once per run and cached by its
id; an embedder failure falls back to the lexical signals
(`repetition.embedding_unavailable`).

| Signal | Rule |
|--------|------|
| Exact | Equal normalized text (case, accents, punctuation and bracketed tags such as `[F1]` / `[sin verificar]` ignored). |
| Shingles | Word 3-gram Jaccard ≥ `AGORA_REPETITION_NGRAM_THRESHOLD` (0.5). |
| Embedding | Cosine ≥ `AGORA_REPETITION_SIMILARITY_THRESHOLD` (0.94). |

| Kind | Compared with |
|------|---------------|
| `exact` / `near_duplicate` | The speaker's latest 8 turns: in the current topic segment, or before the latest topic change (flag `after_topic_change`). An exact match wins; the newest match is reported. |
| `circular_exchange` | For each party the turn addresses or answers: the pair's last turns in the segment alternate `B1, A1, B2, A2` (the new turn) with `A2` repeating `A1` and `B2` repeating `B1` (the same back-and-forth twice). |
| `repeated_challenge` | Each challenge the turn created, against the challenges the same target already **answered** from the same source (the turn repeats that challenge's source turn). |

Exemptions (a valid argument is never flagged; the same topic alone is
never repetition):

- **New evidence**: the turn cites a passage (chunk) the speaker had not
  cited in the segment: nothing is flagged.
- **Legitimate clarification**: the turn answers a `clarification` or
  `question` challenge addressed to it: own and circular repetition are
  not flagged (a repeated challenge it makes still is).
- **Meaningful change**: the sentences not contained in the compared
  turn (3-gram containment below the n-gram threshold) hold ≥ 40 % of
  the words and, with an embedder, that novel part is not itself similar
  to the compared turn. A paraphrase is entirely "novel" lexically, so
  its whole-text cosine decides.

Threshold calibration (offline, `multilingual-e5-small` cached in
`data/models`, `passage:` vectors): four Spanish paraphrase pairs scored
0.967–0.977 and four pairs of different arguments on the same topic
0.876–0.908 (e5 scores are compressed), so the default 0.94 sits between
them. Tests use the hashing backend or stub vectors with injected
thresholds.

Effects (the published text is never altered and nothing is
regenerated, so there is no loop):

| Effect | Behaviour |
|--------|-----------|
| Persistence | Flags go to `repetition_flags` (migration 22) in a short transaction under `DebateContext.write_lock`, after the turn's own transaction and announcements; a failure is logged (`repetition.check_failed`) and only loses the flags. |
| Events | `intervention.flagged` (additive, one per flag, after the turn's events), trace kind `repetition`, log `repetition.detected` with the reason; exemptions log `repetition.exempted`. |
| Repeated challenge | The new challenge is set `dropped` (reason `repeated_answered`) in the same transaction and announced `challenge.resolved`; the `pending_reply` rule never sees it. |
| Coordinator | `CoordinatorState.repetition_flagged`: a party flagged in its last turn loses balance tie-breaks (after turns this round, before recency) until its next turn. `circular_pairs`: a `circular_exchange` ends the pair's challenge-driven priority for the rest of the round, as if `AGORA_MAX_PAIR_EXCHANGES` had been reached (`pair_capped`). Both are rebuilt from the table on resume (`_replay`); older checkpoints load (defaults). |
| Ambiguity | Signal `repetition` (see [Hybrid coordinator](#hybrid-coordinator)). |
| Prompt | The flagged party's next prompt adds one bounded Spanish note naming its turn by number (never quoting it): «Tu intervención n.º N repetía un argumento que ya habías expuesto. No lo repitas: aporta evidencia nueva o atiende otro punto del debate.» |

`AGORA_REPETITION_DETECTION_ENABLED=false` checks nothing (no flags,
no notes, no effect on the coordinator).

### Hybrid memory

**A turn sees the last `memory_recent_interventions` party turns in
full plus, with `memory_summary_enabled`, a structured summary of the
older ones; the summary is memory, never evidence.** (Phase 5; this
supersedes the earlier statement that memory makes no LLM call:
summaries are written by the summarizer model.) The full transcript
stays in SQLite unchanged; memory is per debate.

- **Window** (`orchestration.memory.select_turn_memory`, unchanged): topic
  carryover, moderator messages and speaker attribution as before. The
  turns before the window's first turn are the *older* turns.
- **Summary schema** (`agora.debate.summaries.MemorySummary`, frozen):
  current topic, topic transitions, per-party positions, agreements,
  disagreements, open questions (linked to pending challenge ids),
  evidence refs (existing citations only), verification findings,
  unresolved contradictions, correction refs, moderator instructions,
  pending challenges. Every condensed item is `{text, intervention_ids,
  category, evidence_ids}` with category `documented | contradicted |
  opinion | unverified`.
- **Epistemic rules** (`orchestration.summary`): the LLM only writes
  positions, agreements, disagreements and open questions. Every other
  section is built from rows (`ground_facts`: transcript, claims,
  corrections, challenges). An item stays `documented` only if a
  referenced intervention has a `supported` claim, `contradicted` only
  with a `contradicted` one; otherwise it becomes `unverified`
  (re-checked when rendered). Intervention ids outside the summarized
  range, evidence ids that are not citations of the referenced turns, or
  an unknown party drop the item. A malformed or schema-invalid answer,
  no surviving item (`empty`), or a size over the limit after one trim
  (`over_limit`) rejects the whole version.
- **Incremental update** (`orchestration.memory_keeper.MemoryKeeper`):
  at the start of `select_speaker`, outside the transcript lock, once at
  least `AGORA_MEMORY_SUMMARY_BATCH` older turns appeared since the last
  stored version (valid or rejected, so a rejected batch is not retried
  every turn). Input: the latest valid summary's condensed lists (JSON)
  plus only the turns after it (at most 16), with each turn's verdict
  hint and citation ids. Model `resolve_role_model('summary', …)`,
  through the metered client (`agent_id` `summarizer`, purpose
  `summary`, caller `llm_call_id`), `temperature` 0, timeout
  `AGORA_MEMORY_SUMMARY_TIMEOUT_SECONDS`. Timeouts, budget refusals and
  provider errors store a rejected version (`llm_failed:<cause>`); any
  other failure is logged (`memory.summary_failed`) and ignored. A
  cancellation (pause, stop) propagates; the checkpoint is the previous
  `speak`'s, as for the hybrid coordinator.
- **Prompt** (`render_summary`): the section «Resumen de la conversación
  (no es evidencia; cita solo fuentes documentales)» comes before
  «Intervenciones recientes»; items show their category and `[#n]`
  sequence refs; texts are neutralized like moderator input; the system
  prompts add `SUMMARY_RULES` only when that section is present. Older
  turns not covered by a valid summary (a pending batch, a rejected one,
  or no summary yet) appear as «Intervenciones anteriores aún no
  resumidas (extractos)», the most recent first, within
  `AGORA_MEMORY_SUMMARY_MAX_CHARS`. Disabled summaries keep the Phase 4
  prompt exactly.
- **Never evidence**: the summary is not part of the retrieval query,
  the `<documentos>` block, citation validation or the fact-checker's
  input (which reads the round's stored interventions).
- **Persistence and recovery**: `memory_summaries` (migration 21), one
  row per attempt with `version`, `covers_through_*`, content JSON
  (`NULL` when rejected), rendered `chars`, `status`, `reason`, `model`,
  `llm_call_id`. A run loads the latest valid and latest versions on
  first use, so a restart continues from them; debates and checkpoints
  without summaries work unchanged.
- **Diagnostics**: logs `memory.context_built` (recent count, summary
  version and chars, excerpts, truncations, prompt chars),
  `memory.summary_updated` / `memory.summary_rejected` (version, reason,
  batch size, dropped and downgraded items, trimmed, model,
  `llm_call_id` to join the cost row); trace kind `memory_updated` with
  the same payload.

### Parallel openings

`DebateConfig.parallel_openings` (default `true`, name kept) lets the
round-1 opening statements stream at once
(`orchestration.parallel_openings`, run by the `speak` node). The batch
starts only when the coordinator picks an `opening` turn (so a moderator
directive, a pending challenge or a reply request still goes first) and
at least two parties are still owed an opening, the selected one first
in the configured order; otherwise, and with the flag off, the
sequential path runs unchanged. After the batch every turn is
sequential again.

| Concern | Behaviour |
|---------|-----------|
| Snapshot | Every opener's prompt is built, one after the other, from the same transcript (the rows before the batch's first sequence), with the same pending challenges and memory; no opener sees another opening of the batch. Documentary retrieval runs per party in that preparation step, before any LLM call, so the local embedder and Qdrant are never used concurrently. |
| Budget | Each request's worst case (`MeteredLLMClient.estimate`, the same figure `_open` reserves) is held on the guard at once (`BudgetGuard.reserve_batch`, all or nothing) before any call starts. A refusal (or a model without a price) starts nothing: the selected speaker's already prepared turn streams sequentially, which pauses for budget as usual (`openings.batch_fallback`). A call carrying `metadata['budget_hold']` turns its hold into its own reservation when it opens (synchronously, so no other reservation slips in) and settles it as any call; holds never claimed (calls cancelled before starting) are released when the batch ends, however it ends, after every call settled its ledger row. |
| Concurrency | At most `AGORA_MAX_PARALLEL_LLM_CALLS` (default 3) stream at once (semaphore). |
| Streams | `DebateContext.lives` maps intervention id → live intervention (`live` stays as the first, by sequence); each opener publishes its own `intervention.started` / `token` / `completed` / `cancelled` with its own `intervention_id`. The event bus allocates `seq` without suspending between assignment and fan-out, and block reservations are serialized by a per-debate lock (plus the sequence store's own lock), so concurrent publishers get strictly increasing `seq`. The WebSocket snapshot adds `live_interventions` (all of them; `live_intervention` keeps the first). |
| Sequences | The batch reserves consecutive sequences in the configured order; `turn_sequence` is the last one until the batch ends, so moderator rows written meanwhile go after it (a message still cuts the run, every opener included). A failed opener leaves a gap in the sequences. |
| Order | Completed openings are persisted strictly in the configured order (one finishing early waits for the earlier ones), one at a time, each through the ordinary turn transaction; mentions and challenges are processed in that order, against the snapshot (an opener never answers a challenge it did not see). Fact-checking is unchanged (after the round). |
| SQLite | All of it runs on the run's single connection. `DebateContext.write_lock` (an `asyncio.Lock`) is held by each batch persistence (transaction plus announcements) and by every `SqliteCostRepository` statement (writes until their commit, reads until their cursor closes), so concurrent ledger writes never land inside an open transaction nor run while another task's read keeps an old WAL snapshot open (SQLite refuses that write at once with `database is locked`). No concurrent transactions are ever opened on one connection. |
| Failure | An opener whose call fails is announced `intervention.cancelled` (reason `execution_failed`), traced `execution_failed` (`stage: parallel_opening`), never persisted, and opens later through the sequential opening rule. A run tries one batch at most (`opening_batch_attempted`), so nothing loops. |
| Pause / stop / message | The graph task's cancellation reaches the batch first (the ordered wait is shielded), which cancels every call at once (none waiting for a slot starts), waits for them to settle their ledger rows (`incomplete`), releases the holds and re-raises; the runner announces `intervention.cancelled` for every live intervention. Openings already persisted stay; a resume regenerates the missing ones (a new run may batch again). |
| Checkpoints | The batch runs inside one `speak` step, so no checkpoint holds a half-done batch; the graph state is unchanged and older checkpoints load as before. |
| Diagnostics | Logs `openings.batch_started` (party ids, `reserved_eur`, concurrency), `openings.batch_completed` (persisted, failed, duration) and `openings.batch_fallback` (reason); trace kind `openings_batch` (`started`, `completed`, `fallback`). |

## Orchestration

| Piece | Responsibility |
|-------|----------------|
| Graph | `initialize -> select_speaker -> speak` or `end_round -> fact_check -> select_speaker` (no finish node: a debate ends only through `stop` or its budget); JSON-only state, thread id = debate id, explicit effectively unbounded `recursion_limit` (`RECURSION_LIMIT`, no round or turn limit exists). `initialize` opens round `start_round` (default 1; old checkpoints lack the key). |
| `DebateContext` | Runtime dependencies (repositories, metered client, event sink) closed over by nodes, plus the live intervention mirror. |
| `DebateRunner` | One task and one SQLite connection per running debate; start/stop/pause/resume/shutdown, moderator messages, `end_round`, budget changes and the moderator's verification decisions (retry/skip); maps outcomes to statuses. |
| `ModeratorCommandService` | The single entry point in front of the runner for WebSocket commands: per-debate lock, dedupe, validation, acks (see [Moderator command protocol](#moderator-command-protocol)). |
| `RoundFactCheckStage` | Built by the runner on the debate connection; verifies each finished round and publishes `round.verified` after persisting. |
| `EventBus` | Assigns a per-debate monotonic, durable `seq` (see below); emission is atomic; bounded queue (1000) per subscriber; an overflowing subscriber is dropped. |

**Why one SQLite connection per debate run.** Most repository writes
commit per statement and roll back on errors; the writes that must land
together run inside one caller-owned transaction (see
[Transactions and crash consistency](#transactions-and-crash-consistency)). A connection shared by concurrent
debates could commit or roll back another debate's half-done work. A
private connection per run avoids that; SQLite in WAL mode serializes
writes across connections. API request handlers share one connection and
serialize the only write (debate creation) with a lock.

| Outcome | Status | Reason |
|---------|--------|--------|
| Graph completes | never: debates have no round limit (`finished` only in debates stored by older versions) | — |
| Moderator stop | `stopped` | `moderator_stop` |
| Moderator pause | `pausing`, then `paused` | `moderator_pause` |
| Automatic pause (config `pause_after_each_intervention`) | `paused` | `auto_pause` |
| Server shutdown | `stopped` | `server_shutdown` |
| Crash (found at next startup) | `interrupted` | `server_crash` or `server_crash:checkpoint_mismatch` |
| Budget refusal | `paused` | `budget_exhausted` or `pricing_unavailable` |
| Round verification `failed` or `paused` (budget) | `awaiting_verification` | `verification_failed` |
| LLM error | `failed` | `llm_timeout`, `llm_authentication`, `llm_rate_limit`, ... |
| Unexpected error | `failed` | `internal_error` |

On stop, the live intervention is announced as `intervention.cancelled`,
its partial text is discarded and the open round is closed `cancelled`.
A pause cuts the turn the same way but keeps the round open (see
[Pause and resume](#pause-and-resume)).

The `fact_check` node runs after `end_round`, so `round.verified` comes
before the next `round.started` and before the final `debate.status`.
Its outcome is stored per round:

| Round verification | When | Debate |
|--------------------|------|--------|
| `completed` | Claims extracted and assessed (possibly none) | Continues |
| `failed` | Invalid JSON or schema, LLM error (`invalid_output: …`, `llm_error: …`), reply cut twice for lack of room (`truncated_output: …`), source policy refusal (`external_source_disabled`), longer than `AGORA_FACT_CHECK_TIMEOUT_SECONDS` (`timeout`), unexpected error (`internal_error`), crash (`interrupted`) | `awaiting_verification` |
| `paused` | Budget refusal (`budget`) | `awaiting_verification` |
| `skipped` | The moderator continued without verifying a `failed`/`paused` round (its error is kept) | Continues; never shown as verified |
| `cancelled` | Stop or shutdown during the verification | `stopped` |
| `not_applicable` | `fact_check_enabled = false`; no LLM call, `model` and `cost_eur` are `null` | Continues |

- **Never advances on failure**: a `failed` or `paused` verification
  raises `VerificationAwaitingDecision` after `round.verified` is
  published. The runner leaves the debate `awaiting_verification`
  (reason `verification_failed`) and publishes an `error` event; the
  runner task ends, so no connection is held while waiting.
- **Idempotent**: a round already `completed`, `cancelled`,
  `not_applicable` or `skipped` is neither re-verified nor re-announced;
  one already `failed` or `paused` raises the awaiting signal again
  without any call.
- **Never invented**: a failed or skipped round has no verdicts, gives
  no feedback and is never shown as verified.
- `cost_eur` is the sum of the round's `fact_checker` ledger rows over
  every attempt (see [Attempts and cost](#attempts-and-cost)).
- The timeout is enforced with `asyncio.wait_for` over the whole round
  verification; the metered client settles the cut-off call as
  `incomplete`.

### Verification decisions

While a debate is `awaiting_verification`, the moderator sends one of
two WebSocket messages. Both run as a tracked task like `start`
(cancellable by `stop`, same outcomes); in any other status they answer
`not_awaiting_verification`.

| Message | Effect |
|---------|--------|
| `retry_verification` | Debate `running`; a new attempt verifies the **persisted** interventions of the awaiting round (nothing is regenerated). Success continues; failure returns to `awaiting_verification` with the new error. |
| `skip_verification` | The round becomes `skipped` and is published; the debate continues. |

Continuing means the next round:

1. The runner seeds `next_sequence` from storage (highest stored
   sequence + 1), so the checkpoint check of startup recovery stays
   valid.
2. The graph starts with `start_round = N + 1`; `initialize` replays the
   persisted interventions of earlier rounds into the coordinator (last
   speaker, turn history) before opening that round.
3. The recursion limit is the same unbounded constant.

Both decisions are moderator commands (ids, acks, `expected_status`;
see [Moderator command protocol](#moderator-command-protocol)). A
verification refused for budget needs `set_budget` first, then
`retry_verification`.

### Debate lifecycle

**Every status write goes through one table**
(`agora.debate.lifecycle.TRANSITIONS`). `SqliteDebateRepository.update_status`
enforces it atomically (`UPDATE … WHERE status IN sources_of(target)`),
so the graph, the runner's `_settle` and the task-less stop all obey
it; startup recovery checks its own targets with `ensure_transition`.
An invalid move raises `InvalidStatusTransitionError`.

| From | Allowed targets |
|------|-----------------|
| `created` | `running`, `stopped`, `failed` (cancel/crash before the graph marks `running`) |
| `running` | `pausing`, `paused`, `awaiting_verification`, `stopped`, `finished`, `failed`, `interrupted` |
| `pausing` | `paused`, `stopped`, `failed` |
| `paused` | `running`, `stopped` |
| `awaiting_verification` | `running`, `finished`, `stopped`, `failed` (internal error in a skip) |
| `interrupted` | `running`, `stopped` |
| `stopped`, `finished`, `failed` | Nothing (terminal) |

- A same-state write of a non-terminal status is allowed and only
  replaces the reason (a retry writes `running` twice; a pause while
  `paused` is a no-op). Terminal statuses accept nothing, not even
  themselves.
- `created` is only ever an initial status; `add` still stores any
  status, so historical rows of every status stay readable.
- "Budget exhausted" is not a status: it stays `paused` with reason
  `budget_exhausted` or `pricing_unavailable`. A moderator pause is
  `paused` with `moderator_pause`; an automatic pause is `paused` with
  `auto_pause`.
- `pausing` is persisted while the active task is being cancelled.
- `STOPPABLE_WITHOUT_TASK` (`pausing`, `paused`, `awaiting_verification`,
  `interrupted`): `stop` persists `stopped` / `moderator_stop` directly
  and closes open rounds `cancelled` with `round.completed`.

### Pause and resume

**Pause** (`DebateRunner.pause`) applies only to a live, unsettled run:

1. `running → pausing` (reason `moderator_pause`) is persisted on a
   separate connection.
2. The task is cancelled with no await in between, so it cannot write
   another status first; a racing status write is refused by the
   lifecycle guard.
3. `_settle` publishes `pausing`, announces `intervention.cancelled
   {reason: moderator_pause}` (the partial text is never stored), keeps
   the open round `running`, persists `paused` / `moderator_pause` and
   publishes no `error` event. The metered client settles the cut call
   as `incomplete`.
4. The ack is sent once `paused` is persisted.

**Automatic pause** (`DebateConfig.pause_after_each_intervention`): no
task is cancelled. `speak` marks a stored party turn (the whole batch of
parallel openings counts once) on the run context; the next
`select_speaker`, when it picks another party speaker, raises `AutoPause`
before any tie-break call, and the runner settles it like a budget
refusal: `paused` / `auto_pause`, round left `running`, no `error` event,
nothing cut (the turn is already stored and announced). The mark lives
only in the run, so a resumed run never pauses before its own first turn
(no pause loop) and a restart changes nothing: `resume` continues
mid-round from the transcript as after any pause. Not paused: moderator
entries, fact-checks, and the end of a round (the pause after the last
turn of a round comes at the next round's first speaker). Moderator
messages, questions, topic and budget changes work while paused as usual.

A pause during a round verification calls
`RoundFactCheckStage.cancel_as_pause()`: the cut attempt is stored
`paused` with error `moderator_pause` (not `cancelled`, which is final).
Claims are only written by a successful attempt, so nothing partial is
kept. Already `pausing`/`paused` → accepted no-op; any other status →
`not_running`.

**End round** (`DebateRunner.end_round`, moderator command `end_round`):
forces the open round (the question) to close. Valid while `running` or
`paused` (`not_running` otherwise); a round already ending or closed is
accepted without change.

- `running`: the task is cancelled with reason `moderator_ended` like a
  moderator message that cuts a turn (the turn in progress is discarded,
  `intervention.cancelled {reason: moderator_ended}`, the status stays
  `running`) and the run is relaunched (`continue`) with the round
  forced to end: `select_speaker` decides `EndRound(moderator_ended)`,
  the round completes (`round.completed {reason: moderator_ended}`), its
  verification runs and the next round starts as after a natural end.
- `paused`: the open round is completed at once (`round.completed`, same
  reason) and its verification runs right away in a short internal run
  (action `close_round`, via `_resume_point`: the same fact-check stage,
  `round.verified`, budget refusal and failure handling as after a
  natural end). The debate is `running` while the reviewer works and
  then `paused` with reason `moderator_ended` (no `error` event), without
  starting the next round, so the moderator can send `change_topic` (the
  new question applies to the next round). If the verification fails or
  the budget refuses it the debate is `awaiting_verification` as usual
  (retry/skip start the next round on their own, with the current topic).
  A `pause` or `stop` during the verification behaves as for any run
  (`paused` verification resumed by `resume`). `resume` then finds the
  highest round `completed` and verified (`_resume_point`: the stage
  leaves a settled round alone) and starts the next round directly. The
  persisted rounds are the only state, so this survives a restart.
  Decision: the `running` branch keeps starting the next round by
  itself after the forced end (the moderator did not ask to stop).
- Recorded `pending` like the other task commands; startup recovery
  cannot confirm its effect from the status, so a pending one settles as
  `command_interrupted`.

**Resume** (`DebateRunner.resume`) is allowed from `paused` (any reason)
and from `interrupted` unless the reason contains `checkpoint_mismatch`
(`not_resumable`). It is never automatic: startup, recovery and a
WebSocket reconnect never resume. `_prepare` re-checks the budget with
the guard seeded from the ledger and refuses (`budget_exhausted`) when
nothing remains or less than a lower bound of the next call (one
intervention's max output tokens at the cheapest known participant
price).

`_resume_point` reads the persisted rounds:

| Highest round | Continuation |
|---------------|--------------|
| None yet | Round 1 |
| Not `completed` (`running` after a pause, `cancelled` after a crash) | Mid-round: `initial_state(start_round=N, resume_round=True, next_sequence=max+1)`; `initialize` calls `RoundRepository.reopen_round` (same row back to `running`, `round.started {resumed: true}`) and `_replay(include_open=True)` replays the open round's interventions (counts, caps, pending replies, last speaker) |
| `completed`, verification `paused`/`moderator_pause` | A new verification attempt (Phase 3.1 retry semantics) |
| `completed`, verification missing | Runs normally |
| `completed`, verification `failed` or budget-paused | `awaiting_verification`: the moderator decides retry/skip explicitly |
| `completed`, verification settled | Next round |

Completed interventions are never regenerated; a cancelled one is not
counted.

**Why not LangGraph `interrupt()`** (evaluated on langgraph 1.2.22):

| Fact | Consequence |
|------|-------------|
| `interrupt()` raises `GraphInterrupt` only where a node calls it (cooperative) | It cannot stop a model stream awaiting inside `speak` |
| `Command(resume=…)` re-executes the interrupted node from its start (documented in `langgraph.types.interrupt`) | It would regenerate the cut intervention |
| The runner already cancels tasks and the persisted transcript is the source of truth | The continuation model is kept: a fresh invocation, thread id = debate id, new optional state key `resume_round` read with `.get`, so old checkpoints stay compatible |

### Moderator command protocol

**All moderator actions are WebSocket commands handled by
`orchestration.commands.ModeratorCommandService`** (one per app, on
`app.state.commands`). It adds no second orchestration: the runner still
owns tasks and outcomes.

```json
{"type": "pause", "command_id": "c-1", "expected_status": "running"}
{"type": "set_budget", "command_id": "c-2", "payload": {"max_cost_eur": 2.5}}
```

| Rule | Behaviour |
|------|-----------|
| Types | `start`, `stop`, `pause`, `resume`, `end_round`, `retry_verification`, `skip_verification`, `moderator_message`, `change_topic`, `set_budget` |
| `command_id` | Client-generated, `[A-Za-z0-9_-]{1,64}`; optional (legacy bare `{type}` messages keep working: nothing on success, `error` on rejection) |
| `payload` | Object, per type (see the sections below); unknown keys are ignored |
| `expected_status` | Optional; differs from the persisted status → `stale_command` |
| Ordering | One `asyncio.Lock` per debate serializes every command, from any connection, in arrival order |
| Dedupe | Table `moderator_commands`, `UNIQUE(debate_id, command_id)`, checked under the lock: a duplicate id replays the stored ack and is never applied again (also for concurrent duplicates, after a disconnect and after a restart; see [Durable commands](#durable-commands)) |
| Ack | `command.accepted {command_id, type}` or `command.rejected {command_id, type, code, message}` (Spanish `message`), only to the sender, `seq: null`, after the effect and its record are committed |
| Malformed | A valid `command_id` → `command.rejected invalid_message`, not recorded; an invalid `command_id` itself → legacy `error invalid_message` |

**When the ack is sent.** `stop` waits for `stopped`; `pause` for
`paused`; `start`, `resume` and the verification decisions for the run's
first persisted status change (`DebateContext.status_persisted`,
`DebateRunner.wait_status_change`); a message or topic change once its
row is persisted and announced (and the run relaunched, if it cut a
turn); a budget change once the limit is stored and applied.

**Why acks are not bus events.** They answer one sender; a broadcast
would reach clients that did not send the command, and the state change
it confirms is already broadcast as `debate.status` with a `seq`.

Rejection codes (`REJECTION_MESSAGES`):

| Code | When |
|------|------|
| `debate_not_found` | Unknown debate |
| `invalid_message` | Malformed message or unknown type |
| `invalid_payload` | Payload fails validation (specific Spanish message) |
| `invalid_recipient` | `addressed_to` unknown or not a participant of this debate |
| `invalid_reference` | `refers_to_intervention_id` is not a party intervention of this debate |
| `stale_command` | `expected_status` differs from the persisted status |
| `not_startable` | `start` on a debate that is not `created` |
| `already_running` | A run is live (e.g. a second concurrent `resume`) |
| `not_running` | `pause` without a live run; `end_round` unless the debate is `running` or `paused`; `stop`, messages and topic changes in `created` or a terminal status; `set_budget` on a terminal debate |
| `not_resumable` | `resume` outside `paused`/`interrupted`, or after `checkpoint_mismatch` |
| `budget_exhausted` | `resume` precheck finds no room for the next call |
| `not_awaiting_verification` | `retry_verification`/`skip_verification` outside `awaiting_verification` |
| `budget_below_committed` | `set_budget` below the committed amount (stated in the message) |
| `command_interrupted` | A `pending` command whose effect cannot be confirmed from the persisted state (restart, or the effect raised); message «El servidor se reinició antes de confirmar el comando; revisa el estado del debate.» |

### Durable commands

**A command's effect and its record commit together, or the record says
exactly what happened.** Two write patterns, chosen by the effect
(`orchestration.commands`):

| Pattern | Commands | Rule |
|---------|----------|------|
| Same transaction | `moderator_message` / `change_topic` stored without cutting a turn, `set_budget` | The `accepted` record is written in the effect's own transaction on the same connection: both commit or neither does. A failed record write leaves the effect unapplied and unacknowledged (a live budget guard limit is restored). |
| Pending-first | `start`, `stop`, `pause`, `resume`, `retry_verification`, `skip_verification`, and `moderator_message` while a run is live (it may cut the turn) | The record is committed `pending` with `observed_status` (the status it was validated against) before the effect, then settled `accepted`/`rejected` once the effect is persisted. A message's pending record is settled in its moderator row's transaction. No write transaction stays open while the effect awaits a task. |
| Early rejection | `stale_command`, runner guards of pure-SQLite commands | Stored `rejected` directly. |

The ack is sent only after the settling commit.

**One settle rule** (`orchestration.recovery.settled_command`, shared by
startup recovery and the service): `accepted` when the persisted status
shows the command's effect, else `rejected` / `command_interrupted`.

| Command | Accepted when |
|---------|---------------|
| `start`, `resume`, `retry_verification`, `skip_verification` | `observed_status` is a status the command launches from (`created`; `paused`/`interrupted`; `awaiting_verification`) and the current status differs |
| `pause` | Now `pausing`/`paused`, and `running`/`pausing`/`paused` when validated |
| `stop` | Now `stopped`, and not terminal when validated |
| `moderator_message` | Never: a pending one means its row was never stored |

**Cancellation safety.** `handle` runs each command in a task held by
the service and awaits it through `asyncio.shield`: a client that
disconnects (or a cancelled socket receive loop) only stops waiting for
the ack. The command still settles; a resent id replays the stored
result. An effect that raises or is cancelled settles its pending row
with the settle rule before the error goes on. A pending row seen under
the lock (its settle write failed) is settled and stored there, never
re-applied, so an id never gets two different answers. A debate deleted
before the settle answers `debate_not_found`, never `accepted`.

**Restart.** Startup settles every leftover `pending` row before serving
(see [Startup recovery](#startup-recovery)), so a duplicate after a
restart replays that outcome. **Shutdown**:
`ModeratorCommandService.shutdown(timeout=5)` runs in the app lifespan
before `DebateRunner.shutdown`; it waits up to 5 s for commands in
flight, then cancels the rest, which settle their rows (or leave them to
startup recovery).

### Moderator messages and topic changes

**Moderator input is part of the one ordered transcript.** Both are
`interventions` rows with `speaker_id 'moderator'`
(`MODERATOR_SPEAKER_ID`), announced with the existing
`intervention.completed` (no `started`/`token` events) and listed by the
REST detail and the snapshot. They never count against party caps or
`max_interventions`, are never a claim source and never evidence.

| Command | Payload (`agora.debate.moderation`) | Row |
|---------|-------------------------------------|-----|
| `moderator_message` | `text` (trimmed, 1–2000), `addressed_to?` (participating party id), `message_kind?` `question` (default) \| `clarification` \| `challenge` \| `instruction`, `refers_to_intervention_id?` | `kind 'moderator'`, `message_kind`, `addressed_to`, `refers_to_intervention_id` |
| `change_topic` | `topic` (trimmed, 1–2000, same bound as the question) | `kind 'topic_change'`, `content` = new topic |

- Accepted in `running`, `pausing`, `paused`, `awaiting_verification`
  and `interrupted`; outside `running` the row is only persisted (status
  untouched; the next continuation reads the transcript). Every check
  runs before anything changes, so an invalid message never cuts a turn.
- Sequence = next free (past a sequence reserved for a turn in
  progress); round = latest round number (0 before any round).
- **Message while a turn is open** (selected or streaming;
  `DebateContext.turn_sequence`): cancel reason `moderator_message`
  (`intervention.cancelled {reason}`, partial never stored, call settled
  `incomplete`, round open, no status write), persist the message, then
  relaunch with the internal action `continue` (the resume path without
  the `paused` guard or budget precheck; status stays `running`).
- **Message between turns, and every topic change**: persisted under the
  context's `transcript_lock` without cancelling. A topic change during a
  turn lands right after it and applies from the next turn (keeping the
  turn already paid for).
- **Directed turns**: a message addressed to one party is a directed
  question with its own stored lifecycle; `select_speaker` reads the
  pending questions from the table every turn (see
  [Directed questions](#directed-questions); the transcript rule
  `pending_directive` is only the fallback of a context built without a
  question repository). Messages to everyone never direct a turn.
- **Current topic** (`current_topic`): the latest change, else the
  question. Retrieval queries the current topic plus the latest
  post-change party turn (never moderator rows); feedback topic tokens
  use it; unresolved contradictions stay selected.
- **Memory** (`orchestration.memory.select_turn_memory`; older turns:
  see [Hybrid memory](#hybrid-memory)):
  `memory_recent_interventions` counts party turns only; after a topic
  change at most `TOPIC_CHANGE_CARRYOVER` (2) earlier turns are carried;
  up to `MODERATOR_MESSAGES_LIMIT` (3) moderator messages inside the
  window plus the directed question this turn answers (the latest
  pending one of the speaker, from `directed_questions`).
- **Prompts**: a «Mensajes del moderador» section, `MODERATOR_RULES` in
  the system prompt only when there is moderator input (untrusted, never
  evidence or a citable source, the addressed speaker answers), and after
  a change «Tema actual del debate (fijado por el moderador): …» with the
  previous topic. Moderator text is neutralized (`moderator_text`: tags,
  `[F/E n]`, correction markers, single line).
- **Recovery**: moderator rows written between turns are not in the
  checkpoint; a checkpoint `next_sequence` between the highest party
  turn + 1 (`RecoveryStore.max_party_sequence`) and the highest row + 1
  is consistent, so they never cause `checkpoint_mismatch`.

### Directed questions

**Every accepted moderator message addressed to one party ends
`answered`, `cancelled` or `unanswerable`.** A debate has no round or
turn limit, so a question to a party of the debate can always still be
answered while it runs and none is refused for lack of turns (the
former `question_unanswerable` rejection and its feasibility check were
removed with the limits). States live in `agora.debate.questions`,
scheduling rules in `orchestration.directed_questions`, rows in
`directed_questions` (migration 17).

| Transition | When | `reason` |
|------------|------|----------|
| → `pending` | The message is accepted (any `message_kind`, exactly one `addressed_to`); the row is written in the moderator row's transaction | — |
| `pending` → `answered` | The party turn whose prompt presented it is stored; marked in that turn's transaction (`response_intervention_id`) | — |
| `pending` → `cancelled` | The debate becomes `stopped` or `failed` | `debate_stopped` / `debate_failed` |
| `pending` → `unanswerable` | The debate is `finished` with the question pending (debates stored by older versions; none finishes now) | `no_turns_left` |

Statuses only move forward, once. Pause, resume and restart leave
pending rows untouched.

**Scheduling and attribution.**

- Directive: the latest pending question whose target is eligible
  (below its per-round cap); a question whose target is at its cap
  waits for the next round, and older ones surface once the newer is
  answered.
- A turn answers at most one question: the latest pending question of
  its speaker whose moderator row precedes the turn. It is captured by
  id when the prompt is built (the prompt quotes it) and marked
  answered in the turn's own transaction; a turn never resolves an
  unrelated question, nor one created during the turn.
- `answer(…, debate_id, speaker)` refuses a question of another debate
  or target.

**Terminal settle.** Every terminal status write goes through
`SqliteDebateRepository.update_status`, which settles the pending
questions in the same commit (`UPDATE … RETURNING`) and returns
exactly the rows it settled; only those are announced, right after the
terminal `debate.status`. Startup runs `settle_terminal_questions` for
terminal debates that still have pending rows (a status written before
migration 17 or by an older process) and announces them.

**API and events.** `directed_questions` (oldest first) in the REST
detail and the snapshot; `question.updated` on creation (right after the
moderator row's `intervention.completed`), on answer (after the
answering turn's `intervention.completed` and its correction events)
and on terminal outcomes. Payload and entry share one shape
(`question_payload`): `id`, `moderator_intervention_id`, `target_party`,
`status`, `response_intervention_id`, `reason`, `created_at`,
`resolved_at`. Clients replace by `id`.

### Budget changes

**`set_budget {max_cost_eur}` replaces the debate's limit; it never
resumes, pauses or changes the status.**

| Rule | Behaviour |
|------|-----------|
| Payload (`agora.debate.budget.parse_budget`) | A JSON number only (bool, string, null refused; NaN refused as not finite), > 0, at most 4 decimals (`BUDGET_DECIMALS`), at most `Settings.max_budget_eur` (`AGORA_MAX_BUDGET_EUR`, default 100 €) |
| Committed | Ledger total over every accounting status, or while a run is live `max(ledger, guard.spent + guard.reserved)` (`BudgetGuard.committed`, `DebateRunner.committed_eur`) |
| Lower bound | Below committed → `budget_below_committed`; equal is accepted (remaining 0); lowering is allowed down to it |
| Statuses | Every non-terminal one, `created` included; terminal → `not_running` |
| Live run | `BudgetGuard.set_limit` re-checks and changes the limit synchronously (no reservation slips past); restored if the write fails |
| Persistence | `SqliteBudgetRepository.apply` writes `debates.config.max_cost_eur` and a `budget_changes` row in one transaction, guarded by `status NOT IN terminal` |
| Event | `budget.updated {max_cost_eur, previous_eur, committed_eur, remaining_eur, command_id}` (decimal strings, remaining never negative) |

To continue a `paused` / `budget_exhausted` debate: `set_budget`, then
`resume`. For an `awaiting_verification` round with error `budget`:
`set_budget`, then `retry_verification` (interventions and speaker calls
unchanged, claims never duplicated).

### Durable event ordering

`seq` is allocated hi/lo per debate through the `EventSequenceStore`
port (SQLite adapter on its own connection, atomic
`INSERT … ON CONFLICT … RETURNING`).

- The bus reserves blocks of 256 and persists the high-water mark, so
  there is no write per token.
- A fresh process loads the persisted high water: new `seq` values and the
  snapshot cursor are above everything emitted before the restart.
- `seq` may have gaps (unused rest of a block). Clients must only rely on
  "strictly increasing".
- `publish` may suspend while reserving a block; the speak node updates
  the live mirror right after publishing.
- Each intervention stores the `seq` of its `intervention.completed`
  event (`event_seq`). Tokens stay ephemeral.

### Transactions and crash consistency

**Writes that must land together run in one short, caller-owned
transaction.** `persistence.sqlite.transaction.transaction(conn)` (port
`agora.debate.ports.UnitOfWork`, adapter `SqliteUnitOfWork`) is the only
unit of work; there is no distributed transaction framework.

| Rule | Behaviour |
|------|-----------|
| Begin | `BEGIN IMMEDIATE`: the write lock is taken on entry, so the writes inside never fail half-way on a busy database |
| End | Commit when the block ends normally; rollback on any exception, cancellation included |
| Ownership | The caller that opens it commits; everything inside uses the no-commit repository writes (`insert_intervention`, `record_correction`, the command record `save`, …), never a committing method. The committing methods stay for other callers. |
| Nesting | Refused (`NestedTransactionError`), also over a pending implicit transaction; the outer block rolls back |
| Content | SQL only: never an LLM call, an embedding, a network call or an event publication; events are published after the commit |
| Exclusivity | Nothing else may write on the same connection while a block is open (documented, not lock-enforced; while parallel openings stream, the run's `write_lock` serializes the batch persistence with the ledger, see [Parallel openings](#parallel-openings)) |
| Busy timeout | `BEGIN IMMEDIATE` waits up to the connection's busy timeout (5 s, the sqlite3 default) for another connection's write lock, then raises `database is locked` and writes nothing (a party turn then fails the run) |

**A party turn and everything it causes.** `DebateContext.persist_intervention`
reads the correction candidates first (`plan_corrections`), then writes
in one transaction: the intervention and its citations, the correction
rows and resolution moves, and the directed question it answers. After
the commit it publishes, in order, `intervention.completed`,
`claim.resolved`, `correction.recorded` and `question.updated`;
`event_seq` stays a separate, idempotent post-publish write. The
repetition check then runs outside any transaction (its embedding off
the loop) and writes its flags and repeated-challenge drops in a second
short transaction under the run's `write_lock` (see
[Repetition and circularity](#repetition-and-circularity)); a crash
between the two only loses that turn's flags.

**Cancellation semantics.** aiosqlite runs every queued statement on
its worker thread even when the awaiting task is cancelled, so `BEGIN`
and the commit are awaited shielded: a cancellation during `BEGIN`
rolls back once it has run; a cancellation during the commit surfaces
after the commit has settled. If the turn was stored anyway, it and its
corrections are announced as after a normal commit before the
cancellation propagates, so a stored turn is never reported as
cancelled nor its corrections left silent. A pause that lands while a
block is open waits for it (bounded by the busy timeout).

**Crash.** A crash inside the block leaves nothing of it (SQLite
rollback on the next open): no intervention without its corrections.
Startup recovery then sees a consistent transcript and the debate is
resumable; the turn is regenerated and its corrections are written once.

### Startup recovery

Before serving, the app lifespan runs `reconcile_interrupted_debates`.
For each debate still `running` (left so by `kill -9`, power loss, …),
in its own transaction:

1. Open rounds -> `cancelled`.
2. `pending` ledger rows -> `incomplete` (keeping the worst case).
3. `pending` round verifications and their `pending` attempt rows ->
   `failed`, error `interrupted` (never resumed, so never duplicated).
4. Status -> `interrupted`, reason `server_crash`, unless the crash hit
   a round verification (see below).
5. The checkpoint's `next_sequence` is compared with the persisted
   interventions; a mismatch is logged (ids and numbers only) and the
   reason becomes `server_crash:checkpoint_mismatch`.
6. A `debate.status` event with the message 'El debate se interrumpió por
   un cierre inesperado del servidor.' is published.

**A crash during a verification never lets the debate advance.** The
rule is structural, so it covers the first attempt and any retry: when
the debate has no `running` round, its highest round is `completed` and
that round's verification is `pending`, `failed` or `paused`, the status
becomes `awaiting_verification` (reason `verification_failed`, a Spanish
message naming the round) instead of `interrupted`, even on a checkpoint
mismatch (the continuation seeds its sequence from storage). The
moderator can then retry or skip it after the restart. A crash after the
verification completed but before the next round opened still gives
`interrupted`. `awaiting_verification` debates themselves are not
touched: recovery only changes `running` rows, so a pending decision
survives restarts.

**Phase 4 rules.**

| Found at startup | Result |
|------------------|--------|
| `pausing` (the process died while cancelling) | `paused`, keeping its reason (`moderator_pause` when none); pending ledger rows → `incomplete`, pending verifications → `failed`/`interrupted`; rounds untouched; `debate.status` published |
| Moderator rows after the checkpoint's last turn | Not a mismatch (see [`max_party_sequence`](#moderator-messages-and-topic-changes)) |
| `paused`, `awaiting_verification`, `interrupted` | Untouched |

**Phase 4.1 rules**, in this order after the reconciliation above,
before any command is served:

| Step | Result |
|------|--------|
| `settle_pending_commands` | Every `pending` moderator command is settled with the [settle rule](#durable-commands) from the reconciled status and its `observed_status`; nothing is re-applied, so a duplicate id replays that outcome |
| `settle_terminal_questions` | Pending directed questions of terminal debates get their terminal outcome and are announced |

Recovery is idempotent and **never resumes generation**: `start` on an
interrupted debate answers `not_startable`; only an explicit `resume`
command continues it (see [Pause and resume](#pause-and-resume)).

### Migrations

| # | Change |
|---|--------|
| 3 | `cost_records.call_id` (legacy `legacy-<id>`, unique index) and `accounting_status` |
| 4 | `interventions.truncated` (default 0) |
| 5 | `debate_event_sequences` table and `interventions.event_seq` (nullable) |
| 6 | `documents`, `intervention_citations`, `retrieval_logs` tables; `interventions.evidence_status` and `invalid_citation_markers` |
| 7 | `parties.color` (nullable: legacy rows fall back to `#6B7280`) and `parties.catalog_order` (default 0) |
| 8 | `round_verifications` (one row per debate round), `claims` (with nullable verdict columns), `claim_evidence` (passages per verdict; `document_id` is not a foreign key, like citations), `verification_cache` |
| 9 | `round_verifications.attempt` (default 1) and the `verification_attempts` history table (one row per attempt: status, error, cost, timestamps; unique per debate, round and attempt) |
| 10 | `claims.resolution` (default `open`), `resolved_by_intervention_id`, `resolved_at` |
| 11 | `documents.publication_date`, `effective_date`, `document_version`, `source_title`, `metadata_updated_at`; `claims.flags` and `verification_cache.flags` (default `'[]'`); `claim_evidence.publication_date` and `document_version` |

Historical data after 9–11 stays valid and is never inferred:

| Data stored before | Reads as |
|--------------------|----------|
| Round verifications | `attempt` 1, no history rows (`attempts` empty) |
| Claims | `resolution` `open`, `flags` `[]` |
| Documents | All temporal metadata `NULL` (unknown) |
| Evidence passages | `publication_date` / `document_version` `null` |
| Cache entries | `flags` `[]` (unreachable anyway: `PROMPT_VERSION` changed) |

The `interrupted`, `awaiting_verification` and `skipped` statuses need
no migration (statuses are TEXT).

Phase 4 (`persistence/sqlite/migrations.py`):

| # | Change |
|---|--------|
| 12 | `moderator_commands(debate_id, command_id, type, payload, status, code, message, created_at, settled_at)`: CHECK on `status` (`accepted`/`rejected`), `UNIQUE(debate_id, command_id)`, FK cascade |
| 13 | `interventions.message_kind` and `refers_to_intervention_id` (nullable) |
| 14 | `budget_changes(id, debate_id, previous_eur, new_eur, committed_eur, command_id, created_at)`: decimal text, FK cascade, index `(debate_id, id)`, no AUTOINCREMENT |
| 15 | `intervention_corrections(debate_id, intervention_id, claim_id, ref, kind, created_at)`: `UNIQUE(intervention_id, claim_id)`, CHECK on `kind`, FK cascade on debate and intervention, **no FK on `claim_id`** (re-saving a round re-inserts claims under the same ids) |
| 16 | Rebuilds `moderator_commands` (SQLite cannot alter a CHECK): `status` CHECK adds `pending`; new nullable `observed_status`; settled rows copied unchanged (`observed_status` `NULL`) |
| 17 | `directed_questions(id, debate_id, moderator_intervention_id UNIQUE, target_party, status, response_intervention_id, reason, created_at, resolved_at)`: CHECK on `status`, FK cascade on debate and moderator row, index `(debate_id, status)`; backfilled from the transcript |

| Data stored before 12–15 | Reads as |
|--------------------------|----------|
| Debates | No commands, no `budget_changes` (`[]`); `current_topic` = the question |
| Interventions | `message_kind` / `refers_to_intervention_id` `null`; `corrections` `[]` |
| Content with `[RECTIFICO V-…]` markers | Kept as stored (no backfill); `parse_markers` still reads it, already-resolved claims untouched |
| LangGraph checkpoints | Valid: `resume_round` is read with `.get` |

| Data stored before 16–17 | Reads as |
|--------------------------|----------|
| Moderator commands | Settled as stored, `observed_status` `null` |
| Messages to one party | One `directed_questions` row each: `answered` by the first later turn of its target (two historical questions may share one response), else `unanswerable`/`no_turns_left` (finished), `cancelled`/`debate_stopped` or `debate_failed` (stopped/failed), `pending` (live debate) |
| Content with legacy markers | Kept as stored; already-resolved claims untouched |

`pausing` and the intervention kind `topic_change` need no migration
(TEXT columns).

Phase 5:

| # | Change |
|---|--------|
| 18 | `debate_trace_events(id AUTOINCREMENT, debate_id, ts, kind, round_number, intervention_id, agent_id, payload, created_at)`: FK cascade on debate, index `(debate_id, id)`; no existing table changes (see [Observability](#observability)) |
| 19 | `cost_records.latency_ms INTEGER` (nullable; older rows keep `NULL`) |
| 20 | `challenges(id, debate_id, source_intervention_id, source_agent_id, target_agent_id, target_intervention_id, kind, status, round_number, resolved_by_intervention_id, resolved_round, reason, created_at, resolved_at)`: CHECK on `kind` and `status`, FK cascade on debate and source turn, index `(debate_id, status)`; no backfill (see [Direct challenges](#direct-challenges)) |
| 21 | `memory_summaries(id, debate_id, version, covers_through_intervention_id, covers_through_sequence, content, chars, status, reason, model, llm_call_id, created_at)`: CHECK on `status`, `UNIQUE(debate_id, version)`, FK cascade on debate; no backfill (see [Hybrid memory](#hybrid-memory)) |
| 22 | `repetition_flags(id, debate_id, intervention_id, speaker_id, kind, ngram_score, embedding_score, compared_intervention_id, counterpart_id, challenge_id, after_topic_change, reason, created_at)`: CHECK on `kind`, FK cascade on debate and flagged turn, index `(debate_id, intervention_id)`; no backfill (see [Repetition and circularity](#repetition-and-circularity)) |
| 23 | `claim_extraction_cache(cache_key PK, output, model, created_at)`: parsed claim-extraction replies by prompt hash (see [Token and cost optimizations](#token-and-cost-optimizations)) |

| Data stored before 18–23 | Reads as |
|--------------------------|----------|
| Debates | No trace events (`[]`): diagnostics show usage from the ledger, no decisions and no warnings |
| Cost rows | `latency_ms` `null` (`avg_latency_ms` ignores them) |
| Challenges | None (`GET …/challenges` returns `[]`); mentions are never backfilled |
| Memory | No summary: older turns fall back to bounded transcript excerpts until a summary is made |
| Interventions | `repetition_flags` `[]`; turns are never re-checked |
| LangGraph checkpoints | Valid: the graph state keys did not change, the coordinator is rebuilt by `initialize` from storage on resume, and every Phase 5 coordinator field has a default |

Covered end to end: a database downgraded to migration 17 (schema
compared with a fresh v17 one) and checkpoints stripped of the Phase 5
coordinator fields upgrade, read back identically over REST and resume
(`tests/integration/test_phase5_dynamics.py`).

Phase 6:

| # | Change |
|---|--------|
| 24 | `debates.title TEXT NOT NULL`; rows stored before get `Debate DD/MM/YYYY HH:MM` of their `created_at` in the machine's local time (see [Debate history](#debate-history)) |
| 25 | `intervention_citations.source_title`, `effective_date`, `publication_date`, `document_version`: the cited document's metadata snapshotted when the citation is written; rows stored before take it from documents that still exist, the others stay `NULL` (see [Export](#export)) |
| 26 | `app_settings (key PRIMARY KEY, value JSON, updated_at)`: only the moderator's explicit overrides of whitelisted settings (see [Application settings](#application-settings)) |
| 27 | `external_sources` (PK `debate_id, source_id`; url, title, publisher, published/updated dates, `retrieved_at`, excerpt, `source_kind`, provider, `query_hash`) and `external_searches` (search log: query, `query_hash`, scope, agent, provider, status, counts, `source_ids` JSON, `cost_call_id`, error); both cascade from `debates` (see [Web search](#web-search)) |
| 28 | `intervention_external_citations` (intervention, position, `W` marker, `debate_id`, `source_id`) and `claim_external_evidence` (claim, position, marker, `debate_id`, `source_id`, relation); FKs to `external_sources (debate_id, source_id)`, cascading (see [Web search in debates](#web-search-in-debates)) |
| 29 | `documents.origin` (`upload` default for every stored row, or `web`; CHECK), `origin_url`, `origin_ref` (`<debate_id>/<source_id>`, indexed): set when the row is inserted, never by a re-save (see [Promoting an external source](#promoting-an-external-source)) |

## Knowledge (local RAG)

**Ingestion is separate from debates.** Documents are uploaded, indexed
and removed through `/api/documents`; a debate only *reads* the index.
Everything runs locally: no external embedding API, no web search.

```text
upload ──> dedupe (identity + sha256) ──> read-only managed copy
       ──> extract (PDF/TXT/MD/DOCX) ──> chunk ──> embed (local model)
       ──> Qdrant local mode ──> SQLite row `indexed`
debate turn ──> query ──> embed ──> Qdrant search ──> filter ──> [F1..Fn]
```

| Stage | Behaviour |
|-------|-----------|
| Identity | `document_id = doc-` + sha256(casefolded filename + party)[:16]: the same name for the same party updates that document. |
| Dedupe | Same bytes, same space -> `unchanged` (no re-embedding). Same bytes under another identity -> `409` `duplicate_of`. New bytes -> reindex. |
| Managed copy | `data/documents/<id>/<sha256><ext>`, read-only; originals are never touched. Reindex reads the copy. |
| Extraction | pypdf per page (page numbers kept), python-docx heading sections, Markdown heading sections, plain TXT. Failures (`empty`, `corrupted`, `unsupported`, `scanned`) are stored as `failed` with a Spanish message. |
| Chunking | ~1000 chars, 150 overlap, never across a page or section, whitespace aware, deterministic. `chunk_id = <document_id>:<index>`. |
| Embedding | `Embedder` port; `SentenceTransformerEmbedder` (E5 `query: `/`passage: ` prefixes, L2-normalized) or `HashingEmbedder` (tests). |
| Index | `QdrantVectorIndex`, collection `agora_chunks__<space_id>`, cosine; payload carries document, party, source type, page, section, text. |

### Consistency and ordering

SQLite is the source of truth; the index follows it.

| Operation | Order |
|-----------|-------|
| Index / reindex | Delete old points -> upsert new points -> commit the row `indexed`. |
| Failure | Row becomes `failed` and the document's points are cleared, so no orphan or outdated vectors stay searchable. |
| Removal | Delete points -> delete row -> delete managed copy. |
| Concurrency | The ingestion service's lock serializes ingest/reindex/remove; the app write lock is held only around each SQLite write, so embedding never blocks debate creation. |

`KnowledgeRuntime` builds the stack lazily on the first upload or
documentary turn (startup and listing never load the model). A failed
build is not cached and maps to `503`.

### Embedding space and stale documents

`space_id = slug(model) + '-' + dimension`; each document row records the
space it was embedded in. Vectors of different models are never mixed:

1. On the first build, rows from another space are marked `stale`.
2. Stale documents are not in the active collection, so they are not
   retrieved until reindexed (`POST /api/documents/{id}/reindex`).
3. Reindexing embeds into the new collection; the old one is left on disk.

### Document dates and versions

**Temporal metadata lives in SQLite only and is never inferred.** It is
given by the user, never parsed from a filename or a document's content;
unknown stays `NULL`.

| Field | Rule |
|-------|------|
| `publication_date`, `effective_date` | Strict `YYYY-MM-DD`, real calendar dates |
| `document_version` | Printable text, whitespace collapsed, ≤ 60 chars |
| `source_title` | Printable text, whitespace collapsed, ≤ 200 chars |
| `metadata_updated_at` | Set by every metadata edit |

| Operation | Behaviour |
|-----------|-----------|
| Upload | Optional form fields; blank or omitted keeps what is stored. Invalid values answer `422` before anything is stored. |
| Unchanged upload with new metadata | Applied as a metadata edit; no re-embedding. |
| Reindex, reupload | Stored metadata is preserved (`save` never writes the metadata columns of an existing row). |
| `PATCH /api/documents/{id}/metadata` | Only the sent fields change; explicit `null` clears one. Filename, party and source type never change, so ids, chunk ids and citations stay valid. |
| Edit path | `KnowledgeRuntime.update_metadata` writes the row without building the stack: no embedder, no re-embedding, no Qdrant writes. |

Where passages are rendered for the verifier, metadata is joined from
SQLite by `document_id`.

**Versions.** Documents of the same party whose `source_key` (trimmed,
whitespace-collapsed, case-folded `source_title`) matches are versions
of one source. Each document lists the others in `versions`: dated
oldest first, undated last, then by version label and id; never by
upload time. `version_ambiguity` flags a group for review when some
version is undated or two share a date with different labels. The order
never says which version is right.

### Source policy

`LocalSourcePolicy` is enforced where adapters are wired: the factories in
`agora.knowledge.policy` refuse any embedder or index that is not a local
adapter (`ExternalSourceDisabledError`), `require_source` accepts only
`'local'`. There is no fallback to an external provider: web search is
a separate capability with its own service and adapters (see
[Web search](#web-search)), and its results never enter the RAG index.

### Web search

`agora.search` (Phase 6). Two switches, both off by default (D5):

- Global capability: `AGORA_SEARCH_PROVIDER` (`none` | `fake` |
  `perplexity`). `none`
  builds only `DisabledSearchProvider`, which refuses every request at
  the adapter (`ExternalSourceDisabledError`); there is no code path to
  the web. `fake` is the deterministic `FakeSearchProvider` (canned
  results, fixed fake price) for tests and local demos. `perplexity` is
  `PerplexitySearchProvider` (`search/perplexity.py`, authorized by the
  user on 2026-11-28): `POST https://api.perplexity.ai/search` with a
  Bearer key, sending only the bounded query, `max_results` (≤20),
  `country` and `search_language_filter`; results map `title`, `url`,
  `snippet`, `date` and `last_updated` (absent or unreadable dates stay
  unknown) and the publisher comes from the URL host. Fixed price USD
  0.005 per request; failed answers are not billed, interrupted requests
  are. 429, 5xx and connection failures are retryable; error messages
  never carry the provider's text or the key. A provider key
  (`AGORA_SEARCH_API_KEY`, `SecretStr`) is `.env`-only, required by
  `perplexity` (startup refuses it missing), never logged, never in the
  settings registry or the API.
- Per debate: `DebateConfig.web_search_enabled`. Creating (or
  duplicating) a debate with it `true` while the capability is `none`
  is `422` («La búsqueda web no está disponible…»).

`SearchProvider` (port) takes only a bounded query string, language and
country, and returns raw results (url, title, snippet, publication
`date` and `last_updated` only when the provider knows them). Adapters
never download pages. `ExternalSearchService` (one per debate run,
sharing the run's `BudgetGuard` and ledger) enforces, in order: the
source policy (capability and debate flag), the bounded query, dedup of
equivalent queries per debate (normalized hash; a completed search is
served from storage with no request and no cost; concurrent equivalents
share one request), limits per debate and per scope (one intervention
or claim), the budget, a timeout per request, bounded retries with
exponential backoff for retryable errors only, then URL validation,
sanitization and persistence. A final failure raises a typed error
(`SearchTimeoutError`, `SearchProviderError`, `SearchCancelledError`,
`SearchLimitError`); results are never fabricated. A caller's
`asyncio.CancelledError` propagates after the ledger row and the search
log are written.

| Concern | Rule |
|---------|------|
| URLs | Only `http`/`https`, ≤ 2048 chars, port 1–65535, no userinfo, no IP literal outside global unicast (private, loopback, link-local, reserved, multicast, unspecified, and IPv6 addresses embedding a non-public IPv4 one: IPv4-mapped, IPv4-compatible, NAT64 `64:ff9b::/96`, 6to4, Teredo), no `localhost`, `.local`, `.internal` or single-label hosts, no numeric/hex hostnames; path and query are percent-encoded, so a stored URL is ASCII and cannot carry `«»<>` or invisible characters. Invalid results are dropped and counted. The checks are lexical: any future code that fetches a URL must resolve the host and re-check every resolved address right before connecting (DNS rebinding), redirects included. |
| Content | Titles, publishers and excerpts: the raw input is first cut to 4× the output limit, then HTML (`<script>`/`<style>` elements, tags), control and invisible format characters and the delimiters `«»<>` with their look-alikes (`‹›《》〈〉＜＞﹤﹥`, …) are removed with linear patterns, whitespace collapsed, bounded (`AGORA_SEARCH_MAX_EXCERPT_CHARS`). Prompts render sources only through `render_untrusted_sources`: «datos no fiables» blocks after an instruction never to follow instructions inside them. |
| Metadata | `source_id` = hash of the canonical URL; publisher from the provider, else a known name of the domain (BOE, INE, …), else the host; dates only when provided; `retrieved_at` is Agora's clock. |
| Classification | Deterministic by domain/path: `legislation`, `official_statistics`, `primary_source`, `journalism`, `opinion`, `party_publication` (only for party domains passed by the caller; the catalog has none), else `unknown`. A kind never implies the content is true. |
| Persistence | `external_sources` keeps each source as first retrieved in the debate (exact evidence of historical citations); `external_searches` logs every launched search. Apart from `documents`; never indexed. Deleted with the debate. |
| Budget | The provider's fixed price per request is reserved before every request (unknown price: `pricing_unavailable`; no room: `budget_exhausted`), written `pending` to the ledger (purpose `search`, model `<provider>/search`, zero tokens), then closed `actual`, or `incomplete` with the price when the provider bills failed / interrupted requests (`SearchBilling`), else zero. |

Analytics keep search apart from LLM calls: `usage`, `by_model`,
`by_party` and `by_round` cover LLM calls only; `search` (requests,
failed or cancelled, pending, cost, per provider) sums the search rows;
`by_role` lists every purpose, `search` included; `total_cost_eur` is
both. The diagnostic export carries the same analytics; the Markdown
export shows «Coste total» (`total_cost_eur`), the LLM cost and a
«Búsquedas web» line.

Contract change: `AGORA_WEB_SEARCH_ENABLED` (previously rejected when
`true`) no longer exists and is ignored if set; the capability is
`AGORA_SEARCH_PROVIDER`.

#### Web search in debates

Wiring: `DebateRunner` builds one `ExternalSearchService` per run (the
app passes its `search_provider`), sharing the run's `BudgetGuard`, cost
ledger and `cost.updated` observer, only when the capability is on and
the debate has `web_search_enabled`; otherwise no search object exists,
`DebateContext.search` and the fact-check stage's `search` are `None`,
and every prompt, verdict and payload field behaves exactly as before
(pinned by golden digests of pre-T8 prompts, `tests/verification/
golden_local.py`).

| Actor | When it searches | Query | Bound |
|-------|------------------|-------|-------|
| Spokesperson | After local retrieval, only when the turn has fewer than `WEB_SEARCH_MIN_LOCAL_PASSAGES` (2) local passages above the retrieval minimum score (a failed retrieval counts as none), or when a turn that did not search declares its documents do not cover the question (`declares_missing_evidence`: «no consta», «no abordan», «no aportan estudios», «carecemos de datos», «no hemos encontrado evidencia», «sin datos»…; no LLM call). The declaration is checked while the turn streams: the stream pauses at it and the turn searches once; if the web returns sources the stream stops there (the rest is never generated), the partial text is discarded (`intervention.cancelled`, `web_search_retry`) and the turn is generated again with them (one extra LLM call, of which the first one's output was cut short); without sources the same stream goes on to its end (no extra call) | The moderator's directed question the turn answers, else the moderator's latest message sent to the speaker or to every party after the speaker's last turn (`latest_moderator_prompt`), else the current topic (initial question or latest topic change), ≤ 300 chars; never history nor document text | One search per intervention (scope = intervention id), plus the service limits; equivalent queries of the debate are served from storage, so speakers on one topic share one request |
| Fact-checker | Only `factual` claims (party positions need the party's own local documents; predictions, opinions and rhetoric are `not_verifiable`) whose local evidence is empty or whose text has a number, `%` or year, or names a law or regulation (`needs_external_evidence`) | The claim's own text | `AGORA_SEARCH_MAX_PER_INTERVENTION` claims per intervention, one search per claim (scope `claim:<id>`), plus the per-debate limit |

Citation format: local passages keep `[F1]`.. (speakers) and `[E1]`..
(fact-checker); external sources are `[W1]`.. per turn or claim, in a
separate «Fuentes externas recuperadas de internet» section of
`render_untrusted_sources` blocks (verifier: `<fuentes_externas>`),
after the local `<documentos>` block; `[Wn]`-like text inside any
untrusted content is neutralized. Speakers are told to cite them as an
external source, never as sufficient proof and never as proof of a
party's position. `validate_citations` accepts only the `[Wn]` provided
in that turn (an unknown or unprovided `[Wn]` is an invalid marker,
like `[F9]`); valid ones become `Intervention.external_citations`
(`ExternalCitation`: marker, `source_id`, url, title, publisher,
`published_date`, `retrieved_at`, excerpt, `source_kind`, `origin`
`external`). `evidence_status` counts local and external citations.

Fact-checker rules on top of the existing ones (prompt and deterministic
post-validation): external evidence never overrides local evidence by
itself (supporting and contradicting evidence split across local and
external sources is `insufficient_evidence`, high uncertainty, with an
explanation acknowledging the source conflict); a verdict resting only
on external evidence gets flag `external_only` and at least `medium`
uncertainty; absence of results never implies falsity; official
publications are not automatically correct; a party's documented
proposal is kept apart from claims about its effects. Verdicts with
external evidence are never cached. Local evidence refs carry `origin`
`local`; external ones (`ExternalEvidenceRef`) `origin` `external` with
their relation.

Failures never block a turn nor fabricate evidence: any search error
(timeout, provider error, budget or pricing refusal, limit reached) is
logged (`search.skipped`) and the turn or claim goes on with local
evidence only; a claim then left without any evidence says the web
search failed. Requests that reached the provider leave their
`external_searches` row (`failed`/`cancelled`, error code) and ledger
row (`incomplete`); fact-check rounds of web debates add
`web_searches`, `web_search_failures` and `external_source_ids` to the
`verification` trace payload. A pause during a search cancels it: the
search log and ledger rows are closed, no intervention nor citation row
is written.

Persistence (migration 28): `intervention_external_citations` and
`claim_external_evidence` point at the debate's stored source (its first
retrieval), cascade from their intervention / claim and from
`external_sources`. REST detail and `intervention.completed` carry
`external_citations`; findings (REST and `round.verified`) carry
`external_evidence`; the JSON export adds `external_sources` (never
mixed with the local `sources`) and a web search disclaimer; the
Markdown export lists «Fuentes externas citadas (no son documentos
locales)» per intervention, external evidence per finding and a
«Fuentes externas» section with retrieval timestamps. External sources
are never added to the local corpus (promotion is a separate, explicit
user decision).

#### Promoting an external source

External sources are never added to the local corpus silently. The
only path is `POST /api/debates/{id}/external-sources/{source_id}/
promote` with `confirm: true` (the UI sends it after a confirmation
dialog; `400` otherwise). `routes/external_sources.py` builds a
Markdown document from the stored row alone (Agora never downloads the
page; the header says so): title, «Fuente externa obtenida mediante
búsqueda web…» notice, URL, publisher, publication date or «no
disponible», retrieval timestamp, Spanish source kind, then the excerpt.
It goes through the normal pipeline (`KnowledgeRuntime.ingest`: dedupe,
managed copy, Markdown extraction, chunking, embedding, index) as
`web-<debate8>-<source_id>.md`, `source_type` `reference`, `party_id`
only when the request names an active party (validated like an upload),
metadata `source_title` (title, ≤ 200 chars) and `publication_date` only
when known. The row gets `origin` `web`, `origin_url` and `origin_ref`
`<debate_id>/<source_id>`, which makes the promotion unique while the
document exists (`409 already_promoted`; deleting the document makes
the source promotable again). The content is deterministic, so a
concurrent repeat is `unchanged` and also answers `409`. The
`external_sources` row is never modified. The documents list shows
«Origen: búsqueda web».

### Retrieval

`RetrievalService` is independent of the LLM: query -> filters
(`party_ids`, `document_ids`, `source_types`) -> `top_k` -> min score ->
dedupe -> character budget (passages are skipped, never truncated). No
match gives an explicit empty `RetrievalResult`. Every party's documents
are searchable by every speaker, so speakers can cite opponents.

A plain global ranking can still starve a party of its own programme:
in a real debate every passage for both PSOE and PP came from
`psoe.pdf`. `search_for_party` therefore reserves
`ceil(top_k * AGORA_RETRIEVAL_OWN_PARTY_SHARE)` slots (3 of 6 by
default; the product is rounded to 9 decimals first, so float error such
as `25 x 0.28 = 7.000000000000001` never adds a slot) for the speaker's
party. It embeds the query once and runs, in
one worker thread, a search filtered to that party (limit = the
reserved slots) and the global search (limit = `top_k`). Merge: the
party's passages above the min score first, by score, then global
passages by score; deduplicated by chunk id, at most `top_k`, same
skip-not-truncate character budget. A party without documents gets the
global result; a share of `0` is the plain global search. The
fact-checker keeps the plain search. Both accept a precomputed `vector`
(`embed_query`) so `RetrievalCache` can embed a query text once.

The own passages also keep to the same share of
`AGORA_RETRIEVAL_MAX_CONTEXT_CHARS` (2000 of 4000 by default), so a few
long own passages cannot crowd out the global ones; the room they leave
goes to the global ranking. The best own passage is always admitted when
it fits the whole budget, so a small share never empties the reserved
part just because chunks are long. In the prompt, `F1..Fk` are the
own-party block (by score), then the global block.

#### Threshold calibration

E5 compresses cosine scores into a high band, so the floor is
model-specific. Measured with `multilingual-e5-small` on Spanish text:

| Pair | Score |
|------|-------|
| Relevant query and passage | 0.84–0.87 |
| Same topic, wrong passage | 0.78–0.80 |
| Unrelated (football vs. housing programs) | 0.74–0.76 |

The default `AGORA_RETRIEVAL_MIN_SCORE=0.82` sits between the bands. The
gated test `test_real_model_retrieval_under_the_default_threshold` checks
it. Recalibrate whenever `AGORA_EMBEDDING_MODEL` changes; the hashing
backend needs about `0.05`.

The own-party share uses the same floor. On the local index (560
chunks; `pp.pdf` and `psoe.pdf`) the best five filtered chunks per party
scored: «vivienda» PP 0.874–0.862, PSOE 0.878–0.865; «¿Qué propone
para la vivienda?» PP 0.877–0.853, PSOE 0.883–0.870; topic plus a
PSOE-worded reply PP 0.865–0.861, PSOE 0.892–0.877 (the global top 6
was all PSOE). Every reserved PP slot clears 0.82, so no separate floor
is needed.

## Grounded debates

Every debate is documentary (simulation mode was removed in Phase 6):
`POST /api/debates` needs at least one indexed document (`422`, `loc`
`['body', 'config']`, otherwise). `DebateConfig` has no mode field; a
stored `grounding_mode` key is ignored like the other retired keys, and
the API rejects it as an unknown `config` key.

The speak node does, per turn:

1. **Query**: the current topic (the question until the moderator
   changes it) plus the latest party intervention since that change,
   ≤ 1000 chars.
2. **Retrieve** through the runtime's `RetrievalService`, reserving
   the speaker party's share (see [Retrieval](#retrieval)). Any error
   (model missing, Qdrant locked) degrades to "no evidence" with a
   warning; the debate continues.
3. **Log** one `retrieval_logs` row for the merged result: query sha256
   and length, result count, top score (best of both searches), chunk
   ids, latency. No query or passage text.
4. **Prompt**: passages numbered `[F1]..[Fn]` in retrieval order (the
   speaker party's block first, then the global block) inside a
   `<documentos>` block marked as untrusted data. Inside passages `<`/`>`
   become `‹`/`›` and `[F..]` becomes `(F..)`, so a document cannot close
   the block or forge a marker. Rules: cite with `[Fn]`, separate evidence
   from reasoning, mark unsupported claims `[sin verificar]`, absence of
   evidence is not falsity, programs are declared positions.
5. **Stream** through the metered client (the evidence counts towards
   the budget estimate); streamed text equals persisted text.
6. **Validate** markers against the passages of *this* turn. Valid ones
   become `Citation`s (document, chunk, file, page, section, excerpt);
   unknown ones are kept verbatim in `invalid_citation_markers`.
7. **Persist** the intervention and its `intervention_citations` rows in
   one transaction.

| `evidence_status` | When |
|-------------------|------|
| `supported` | At least one valid citation |
| `unsupported` | Passages were retrieved but none was validly cited |
| `no_evidence` | Nothing was retrieved (or retrieval failed) |
| `null` | Moderator rows |

### Document metadata in speaker passages

**Speakers see the same dates and versions as the verifier**, formatted
by one shared function (`knowledge.metadata.format_source_metadata`,
over `SourceContext` built by `source_context`; the verifier's former
`_temporal_meta` is gone).

```text
[F1] (archivo: p.pdf, página: 3, sección: S, partido: PSOE,
publicado: 2023-05-10, versión: v2, vigente desde: 2023-06-01,
fuente: «Programa electoral»)
```

| Rule | Behaviour |
|------|-----------|
| Always shown | Filename (what citations show), `publicado` and `versión` (`desconocida` when unknown, same wording as the verifier) |
| Only when known | `vigente desde`, `fuente` (title) |
| Lookup | `grounding.attach_sources`: one `DocumentLookup.list_documents` per turn (skipped with no passages); missing row → unknown; lookup error → logged, evidence kept |
| Size | Passage texts stay within `retrieval_max_context_chars`; filename/section clipped to 200, party to 64, title/version to 200/60, so each header ≤ `PASSAGE_HEADER_MAX_CHARS` (900) |
| Prompt | `TEMPORAL_RULES` (`orchestration/prompts.py`): never invent dates or versions, old documents are historical evidence and not false, qualify old programmes with their date, name the version cited when several are retrieved |
| Verifier | Output byte-identical for validated data: `PROMPT_VERSION` stays `fact-check-v2`, cache fingerprints unchanged |

Citation validation is unchanged (same `F1..Fn` markers).

### Political accuracy

The prompts tell the model it is a **simulated** spokesperson, never a
real politician or an official representative, and forbid inventing
party positions.

| Scope | Prompt rules |
|-------|--------------|
| Every debate | Passages show their party (or «sin partido»). A party's position may be stated only with a citation to a passage of *that* party; other parties' passages may be cited as theirs. When no passage of the speaker's party was retrieved, the turn adds «No consta documentación de <partido> sobre este punto». Absence of evidence ≠ having no position; `[hipotético]` arguments stay apart from documented positions. |

Only the explicit `party_id` upload field associates a document with a
party; filenames are never used. `FakeLLM` follows the same rules: its
bodies are `[hipotético]`, it never claims an official programme, and it
says «No consta documentación de mi partido sobre este punto» when no
passage of its party is listed.

## Fact-checking

**An independent, politically neutral fact-checker assesses each
documentary round against the local corpus only.** Model knowledge, the
debate itself and the web are never evidence. It runs in
`agora.verification.service.FactChecker`, driven by the `fact_check`
graph node (see [Orchestration](#orchestration)).

| Claim kind | Meaning | Verified? |
|------------|---------|-----------|
| `factual` | Checkable fact: data, figures, events | Yes |
| `party_position` | Attributes a proposal or stance to a party (`target_party_id`, own party included) | Yes, only with that party's documents |
| `prediction` | Future effect or result | No: always `not_verifiable` |
| `opinion` | Value judgement | No: always `not_verifiable` |
| `rhetorical` | Questions, slogans, rhetoric | No: always `not_verifiable` |

| Verdict | Meaning |
|---------|---------|
| `supported` | At least one retrieved passage supports the claim |
| `contradicted` | At least one retrieved passage contradicts it |
| `insufficient_evidence` | No usable, consistent evidence; never read as false |
| `not_verifiable` | Prediction, opinion or rhetoric; carries no evidence |

Each verdict also has a neutral Spanish `explanation`, an `uncertainty`
(`low`/`medium`/`high`) and evidence passages with a relation
(`supports`, `contradicts`, `context`).

### Pipeline per round

1. **Extract**: one batched `claim_extraction` call for all party
   interventions of the round (none when the round has none). The JSON
   output is schema-validated. A claim is kept only when its `quote` is an
   exact substring of the intervention; duplicates within an intervention
   are dropped; at most 3 claims per intervention and 12 per round. A
   party position whose target is not a participant is dropped.
2. **Classify**: predictions, opinions and rhetoric get `not_verifiable`
   deterministically, with no further call.
3. **Retrieve** per verifiable claim through the local `RetrievalService`
   (at most 4 passages, 3000 characters). Party positions query the
   target party's documents first, then the whole corpus. A retrieval
   failure means no evidence.
4. **Decide early**: no passages, or a party position without any passage
   of the target party, gives `insufficient_evidence` with no call.
5. **Cache**: key = sha256 of normalized claim text, kind, target party,
   verifier model, `PROMPT_VERSION` and the sorted evidence fingerprints
   `chunk_id@content_hash@embedding_space@publication_date@effective_date@document_version@source_key`.
   Editing a document's metadata therefore invalidates its cached
   verdicts. Hits are reused (markers remapped by chunk) and flagged
   `from_cache`. When a passage's document hash or embedding space is
   unknown, the claim is never cached.
6. **Verify**: one batched `fact_check` call for the remaining claims
   (identical claims share one entry); passages are numbered `E1..En` per
   claim and carry their document's date, version, effective date and
   source (see [Temporal rules](#temporal-rules)). Outcomes are written
   to the cache.
7. **Post-validate** deterministically (also on cache hits), then apply
   the temporal flags:

| Rule | Effect |
|------|--------|
| Unknown or repeated `E` markers | Dropped; evidence is never fabricated |
| `supported` without a `supports` passage, `contradicted` without a `contradicts` one | `insufficient_evidence`, high uncertainty |
| Both supporting and contradicting evidence | `insufficient_evidence`, high uncertainty; never resolved for either side |
| Party position: passage of another party | Downgraded to `context`, so it cannot prove or refute the position |
| Non-verifiable kind | Always `not_verifiable`, no evidence |

A claim the verifier leaves out keeps no verdict («Sin resultado» in the
UI); when none of the requested verdicts comes back, the round fails.
The result is persisted atomically per round (`save_round`). Each
evidence passage stores a snapshot of its document's `publication_date`
and `document_version` at verification time; a later metadata edit
never changes it.

### Temporal rules

Every passage shown to the verifier states `publicado`, `versión`
(«desconocida» when unknown) and, when known, `vigente desde` and
`fuente`. The Spanish prompt rules: a program documents a position on
its date, not necessarily today; a law in force since a date may have
changed; passages of different dates or versions may describe different
historical positions, not a contradiction; when the documents cannot
establish the current position, answer `insufficient_evidence`; never
infer a change of position from dates alone; an older document is not
false for being older.

Deterministic flags (`claims.flags`, also on findings):

| Flag | When | Effect |
|------|------|--------|
| `temporal_conflict` | Supporting and contradicting passages from different documents of one source and party, or of one party with different known publication dates | `insufficient_evidence`, high uncertainty; never resolved for either side |
| `undated_source` | Every decisive passage comes from an undated document | Uncertainty at least `medium` |
| `multiple_versions` | A decisive passage comes from a source with other versions | Uncertainty at least `medium`; the newest is never preferred automatically |

Conflicts between undated documents stay plain conflicts (no flag). On
a cache hit, flags are recomputed against the current corpus.

### Token and cost optimizations

Phase 5 T8. Rule: grounding and verification quality never change; only
work that would produce the same result is skipped.

| Optimization | Behaviour |
|--------------|-----------|
| Retrieval cache | `agora.knowledge.cache.RetrievalCache`, one per debate run (`DebateContext.retrieval_cache`, shared with the fact-check stage). Query vectors are cached by exact text (parallel openings embed the shared query once for every party quota; a claim is embedded once for its filtered and global searches). Reports are cached (LRU, 256) by service, `corpus_version`, kind, party, exact query, filters and limit: a hit returns the very passages of the uncached search. `QdrantVectorIndex.version` grows on every upsert / delete (`VersionedIndex`), so ingesting, reindexing or removing a document invalidates the reports (vectors stay valid). The query is never normalized, since any rewrite could change the vector. Duck-typed test services bypass the cache. |
| Verification cache | Unchanged (`verification_cache`): normalized claim text, kind, target party, verifier model, `PROMPT_VERSION` and the sorted evidence fingerprints (chunk, content hash, space, temporal metadata). |
| Claim-extraction cache | `claim_extraction_cache` (migration 23, `ExtractionCache` port, implemented by `SqliteVerificationRepository`). Key: sha256 of the exact extraction prompt (intervention ids and texts, question, parties, limits), the extraction model and `PROMPT_VERSION`. Only replies that parsed are stored; the acceptance rules (exact quotes, dedup, limits) always run again. A retried or resumed attempt over unchanged interventions skips the extraction call; editing an intervention, the model or the prompt version extracts again. Cache hits log `llm.cache.hit` (`cache: claim_extraction`). |
| Bounded contexts | Retrieved passages: `AGORA_RETRIEVAL_MAX_CONTEXT_CHARS` (skip, never truncate) and the own-party share; feedback: `FEEDBACK_MAX_CHARS` (2400); memory: `AGORA_MEMORY_SUMMARY_MAX_CHARS` for the summary and the excerpts fallback; coordinator: topic and turn excerpts (240 / 160 chars, last 3 turns, 6 challenge lines); fact-check passages: `max_passages_per_claim` / `max_passage_chars`. Recent turns stay in full (bounded by the word limit). `tests/orchestration/test_bounded_contexts.py` checks each budget. |
| Prompt dedup | The summary's «Fuentes citadas» section lists each file once with all its turns (`- programa_a.txt [#2, #3, #4]`) instead of one line per turn and file. Safety reminders that repeat system rules at the end of the turn prompt (untrusted data, `[sin verificar]`) are kept on purpose. |

Prompt sizes per role are measured by
`tests/orchestration/test_prompt_sizes.py` (a fixed 2-party documentary
FakeLLM debate whose turn texts do not depend on the prompt; chars / 4
as the token estimate). It fails if any role grows past its recorded
baseline. Before → after T8 (calls, total chars, largest prompt):

| Role (purpose) | Before | After |
|----------------|--------|-------|
| Spokesperson (`intervention`) | 9, 55176, 7679 | 9, 54960, 7607 |
| Claim extractor (`claim_extraction`) | 3, 8939, 3063 | 3, 8939, 3063 |
| Fact-checker (`fact_check`) | 3, 10098, 3366 | 3, 10098, 3366 |
| Summarizer (`summary`) | 1, 3368, 3368 | 1, 3368, 3368 |
| Coordinator (`coordination`, built from the transcript) | 1, 1885, 1885 | 1, 1885, 1885 |

The spokesperson prompt is ~78% of the prompt volume; its variable parts
are already bounded, so the remaining savings come from skipped calls
(extraction cache, verification cache) and skipped embeddings (retrieval
cache) rather than from shorter prompts. Not done, to protect
verification quality: sharing passages between claims of one
verification call (each claim keeps its own `E1..En` block, which the
post-validation relies on).

### Attempts and cost

| Rule | Behaviour |
|------|-----------|
| Attempt counter | `round_verifications.attempt` is the latest attempt; each retry adds 1. |
| History | One `verification_attempts` row per attempt, written `pending` before any call and settled after with its status, error and cost. |
| Attempt cost | Round ledger total after the attempt minus before it. A crash-cut attempt keeps `cost_eur` `NULL` («coste desconocido» in the UI). |
| Round cost | `cost_eur` sums the round's `fact_checker` ledger rows over every attempt, so the total is explainable from the ledger. |
| No duplicates | Claims are saved only by a successful attempt, replacing the round's claims atomically. |

### Attribution and injection rules

| Rule | Behaviour |
|------|-----------|
| Neutrality | The prompts never rank or compare parties, endorse positions or declare winners. |
| Party documents | A party's position is supported or contradicted only by documents uploaded with that `party_id`; a program not mentioning a proposal is not opposition to it. |
| Programs | A program proves a party proposes something, not that the measure works. |
| Dates and nuance | The verifier is told to weigh dates, scope and conditions, and follows the [temporal rules](#temporal-rules); metadata and source titles are neutralized like any passage. |
| Untrusted data | Interventions, claims and passages sit inside `<intervenciones>`, `<afirmacion>` and `<documentos>` blocks marked as untrusted; `<`/`>` become guillemets and `[F..]`/`[E..]` become `(F..)`/`(E..)`, so no text can close a block or forge a marker. |
| Local first | The fact-checker's retrieval is only the local `RetrievalService` (anything else is refused with `ExternalSourceDisabledError`); in a web search debate it may also search the web itself, see [Web search in debates](#web-search-in-debates). |

Bump `PROMPT_VERSION` (now `fact-check-v2`, bumped for the temporal
rules) whenever a fact-check prompt
changes, so old verdicts are never reused.

`FakeLLM` answers both purposes deterministically
(`agora/llm/fake_fact_check.py`): at most two claims per intervention (a
sentence with a digit is `factual`, proposal phrasing is an own-party
`party_position`); a claim is `supported` when one passage holds at least
60 % of its long words (for party positions, only target-party passages),
otherwise `insufficient_evidence`. It never answers `contradicted`.

### Feedback to participants

**A contradiction stays in the feedback until its speaker explicitly
corrects it.** From round 2 on, documentary prompts receive a bounded
selection of the findings of **every earlier round** whose verification
is `completed` (`orchestration.feedback.select_feedback`). Failed,
skipped and not-applicable rounds give none.

Selection priority (deduplicated by claim id and normalized text; ties
keep storage order):

1. The speaker's own unresolved contradictions: `open`, then
   `acknowledged` (labelled «Contradicha, reconocida sin rectificar»).
2. Other participants' contradictions relevant to the topic: lexical
   overlap (accent/case-folded words of ≥ 4 chars minus stopwords) with
   the current topic and the last 3 interventions, highest first.
3. Other participants' remaining contradictions, most recent first.
4. The speaker's own `insufficient_evidence` claims of the last 2
   rounds («Evidencia insuficiente: no confirma ni refuta»).

| Cap | Value |
|-----|-------|
| Items | 8 |
| Section | 2400 characters (lines that do not fit are dropped) |
| Quote / explanation | 200 / 240 characters, single-line, neutralized |

The section «Verificación independiente acumulada» shows each line with
its reference and round (`- [V-ab12cd] Tu afirmación (ronda 1) —
Contradicha: «…». …`). Only when it is present do the prompts add the
rules: never present a contradicted claim as fact, insufficient evidence
neither confirms nor refutes, and how to resolve an own contradiction.
Without findings the prompts are unchanged.

**References.** Each claim has a stable `ref` = `V-` + the first 6 hex
of its id hash. Refs are assigned per debate in storage order; a later
colliding claim gets a longer prefix, so an assigned ref never changes.

**Explicit resolution** (`orchestration.corrections`, deterministic, no
LLM): since Phase 4.1 the speaker declares it in a trailing metadata
block that is never shown (see [Structured corrections](#structured-corrections)):

| Block entry `tipo` | Resolution |
|--------------------|------------|
| `rectifica` | `corrected` (final; no longer selected) |
| `reconoce` | `acknowledged` (still selected, after `open` ones) |

- Applies only to a `contradicted` claim of an earlier, `completed` round
  of the same debate whose `speaker_id` is the intervention's speaker.
  Other entries (unknown ref, someone else's claim, insufficient
  evidence, the current round) are ignored and logged.
- Resolutions only move forward; the strongest entry per ref in one
  intervention wins. Silence never resolves anything; interventions are
  never edited.
- Each change is persisted in the turn's transaction and published as
  `claim.resolved`.
- Quotes in the feedback defuse legacy markers and `[V-…]`, and the
  whole user message plus the operator-configured persona fields of the
  system prompt pass through `neutralize_metadata`, so neither a quoted
  claim nor configured text can forge a marker or the sentinel.

The `FakeLLM` speaker starts with a fixed correction sentence
(`RECTIFICATION_SENTENCE`, deliberately free of any rectifying lexicon)
and ends with a block declaring every open own contradicted line it
receives as `rectifica`, which exercises the whole path.

### Structured corrections

**Wording decides nothing: a correction counts only when the speaker
declares it in one trailing metadata block, which the audience never
sees.** The LLM port streams plain text only (no provider structured
output), so the protocol is plain text too:

```text
<visible text, with the correction in the speaker's own words>
⟦METADATOS⟧{"correcciones":[{"ref":"V-ab12cd","tipo":"rectifica"}]}
```

```text
model stream ──> MetadataSplitter ──> MarkerFilter ──> RefFilter ──> WordLimiter
                     │ raw block          │ legacy markers (logged only)
                     │                    └──> tokens == persisted content
                     └──> parse_metadata (after a stream read to its end)
                            ──> plan_corrections ──> turn transaction
                            ──> claim.resolved + correction.recorded
```

| Piece | Behaviour |
|-------|-----------|
| Sentinel (`METADATA_SENTINEL`) | `⟦METADATOS⟧` (U+27E6/U+27E7), case-insensitive, on its own line or right after the text |
| Sentinel family (`MetadataSplitter`) | Characters folded with NFKC + upper-case; `[fence] opener pad METADATOS pad closer [follow]` with openers `⟦ [ 【 « < <<`, closers `⟧ ] 】 » > >>`, pad ≤ 2. The canonical form counts alone; other variants only when followed (≤ 4 whitespace) by `{` or a code fence. A fence right before the sentinel is dropped with it. Candidates are buffered (≤ `SENTINEL_MAX_CHARS`, 48) and released as text once they cannot match. |
| Block | Everything from the sentinel on is withheld: never streamed, never in `content`. Longer than `METADATA_MAX_CHARS` (2048) → dropped and the stream ends (`overflow`, no corrections). |
| Schema (`parse_metadata`) | Strict JSON (no NaN/Infinity, duplicate keys rejected), one optional leading/trailing fence stripped, exactly one key `correcciones`, a list of ≤ `METADATA_MAX_ENTRIES` (10) objects with exactly `ref` (`V-` + 6–64 hex) and `tipo` (`rectifica` \| `reconoce`). A malformed block → nothing; an invalid entry is skipped; text after the block → warning, nothing. |
| When it is parsed | Only when the stream was read to its end; a cancelled, paused or overflowed turn resolves nothing. |
| Legacy markers (`MarkerFilter`) | Well-formed `[RECTIFICO V-…]` / `[RECONOZCO V-…]` are still removed from the stream (≤ 96 buffered chars) but no longer resolve anything (logged). |
| References (`RefFilter`) | Bare and bracketed `V-<6..64 hex>` refs are removed from the visible text (word-boundary rules; `V-8`, `XV-ab12cd` pass) and do not count as words. |
| Word limit | `WordLimiter` counts visible words only. When the speaker has own contradicted claims still `open` or `acknowledged` (`corrected` is final), the stream is read past the limit (`collect_after_limit`, extra visible text discarded) and `max_tokens` gets `metadata_token_allowance` (24 + 20 per entry, ≤ 10 entries); otherwise the limit ends the stream as before. |
| Persistence | `intervention_corrections` row for every accepted entry, written with the resolution move in the turn's transaction (also when the resolution does not move; then no `claim.resolved`). |
| Events | `claim.resolved` when the resolution moves; then `correction.recorded {intervention_id, claim_id, ref, kind}` for every stored row. |
| API | `InterventionOut.corrections: [{claim_id, ref, kind}]` in the REST detail and snapshot. |
| Prompt (`VERIFICATION_RULES`) | Rectify or acknowledge in natural language, never write `V-xxxxxx` in the text, end with one block line listing only own contradicted refs; nothing may follow it. |
| History | Rows stored before keep their content; the UI still renders legacy markers as chips and historical bare refs as finding labels. |

## Embedding model

**`intfloat/multilingual-e5-small`**, chosen because it is:

- multilingual with strong Spanish retrieval quality;
- trained for retrieval (asymmetric `query:`/`passage:` prefixes);
- small enough for CPU-only laptops.

| Resource | Measured on this machine (WSL2, CPU) |
|----------|--------------------------------------|
| Disk | ~471 MB in `data/models/` |
| Dimensions | 384 |
| First load incl. download | ~16 s |
| Load from cache + first 1-chunk upload | ~4.4 s |
| Embedding | ~4 ms per query; 7 chunks ingested in ~0.26 s end to end |
| Retrieval latency (`retrieval_logs`) | 19–44 ms per turn, ~25 ms average |
| Backend RSS | ~1.15 GB after the model loads, ~1.27 GB after a debate |

## HTTP API

| Method | Path | Result |
|--------|------|--------|
| `GET` | `/api/health` | `{"status":"ok"}` |
| `GET` | `/api/parties` | Catalog parties in order, with `color` and their simulated spokesperson |
| `GET` | `/api/models` | Offered models in order: `id`, `label`, `reasoning`, `min_words`, `max_words`, `default_words`, `price_in_eur_per_1k`, `price_out_eur_per_1k` (decimal strings, `null` when unknown), `default` |
| `GET` | `/api/debates/defaults` | Default `DebateConfig`: the new-debate defaults of `/api/settings`; `model` and, unless overridden, `max_words_per_intervention` come from the default model's profile; plus `max_budget_cap_eur` and `web_search_available` (`true` when `AGORA_SEARCH_PROVIDER` is not `none`, so a debate may set `web_search_enabled`) |
| `POST` | `/api/debates` | `{question, party_ids, config?}` (omitted `config` fields take the new-debate defaults of `/api/settings`) -> `201` debate; `422` with `detail` for <2, duplicate or unknown parties, invalid limits, an unavailable `config.model`, words outside the model's range, `web_search_enabled` while no search provider is configured, an unknown `config` key (such as the removed `grounding_mode`), or no indexed document |
| `GET` | `/api/documents` | Document rows (SQLite only; never loads the model) |
| `POST` | `/api/documents` | Multipart `file`, `party_id?`, `source_type?`, `publication_date?`, `effective_date?`, `document_version?`, `source_title?` -> `201` created/updated, `200` unchanged/failed, `409` duplicate (`duplicate_of`), `413`, `415`, `422` unknown party or invalid metadata, `503` knowledge unavailable |
| `PATCH` | `/api/documents/{id}/metadata` | JSON with any of the four metadata fields (`null` clears; unknown fields rejected) -> `200` document; `404` unknown; `422` invalid value (`loc ['body', field]`, Spanish message) |
| `POST` | `/api/documents/{id}/reindex` | `200`; `404` unknown; `410` managed copy missing |
| `DELETE` | `/api/documents/{id}` | `204`; `404` unknown |
| `GET` | `/api/documents/{id}/chunks/{chunk_id}` | The stored passage (file, page, section, text); `404` if not in the active index |
| `GET` | `/api/debates/{id}/challenges` | The debate's direct challenges, oldest first (same fields as the `challenge.*` events); `404` if unknown |
| `GET` | `/api/debates/{id}/diagnostics` | Moderator diagnostics (see [Moderator diagnostics](#moderator-diagnostics)); `404` if unknown |
| `GET` | `/api/debates/{id}` | `{debate, participants, rounds, interventions, costs, verifications}`; `404` if unknown |
| `GET` | `/api/debates` | History page (see [Debate history](#debate-history)): `q`, repeated `party_id` and `status`, `created_from`/`created_to` (`YYYY-MM-DD`), `sort` (`created_at`, `duration`, `cost`), `order` (`asc`, `desc`), `limit` (1–100, default 20), `offset` -> `200` `{items, total, limit, offset}`; `422` invalid parameter |
| `PATCH` | `/api/debates/{id}` | `{title}` (trimmed, 1–200 characters; unknown fields rejected) -> `200` debate, any status; `404` unknown; `422` invalid title (Spanish message) |
| `DELETE` | `/api/debates/{id}?confirm=true` | `204`, the debate and every row it owns (its checkpoint best effort); `400` without `confirm=true`; `404` unknown; `409` running, pausing, paused, awaiting verification, interrupted or being launched (stop it first) |
| `POST` | `/api/debates/{id}/duplicate` | `201` new `created` debate with the same question, parties and config; `404` unknown; `422` like `POST /api/debates` (for example no indexed document) |
| `GET` | `/api/debates/{id}/export?format=markdown\|json` | Download (`Content-Disposition: attachment; filename="<title slug>.md\|.json"`) of an ended debate (see [Export](#export)); default `markdown`; `404` unknown; `409` not ended (`created`, running, pausing, paused, awaiting verification, interrupted, or a live run); `422` unknown format |
| `GET` | `/api/debates/{id}/diagnostics/export` | Download (`<title slug>-diagnostics.json`) of the debate's diagnostics, any status (see [Diagnostic export](#diagnostic-export)); `404` unknown |
| `GET` | `/api/analytics` | Global analytics over every debate (see [Usage and cost analytics](#usage-and-cost-analytics)) |
| `GET` | `/api/debates/{id}/analytics` | One debate's analytics; `404` unknown |
| `GET` | `/api/debates/{id}/external-sources` | The debate's stored external sources (`source_id`, url, title, publisher, `published_date` or `null`, `retrieved_at`, excerpt, `source_kind`) with `promoted`, the local `document_id`, `retrieved_by` (agents whose searches returned it: party ids or `fact_checker`, each once in search order) and `cited_by` (parties citing it in an intervention); `404` unknown debate. The UI folds them in «Fuentes externas del debate (N)», grouped by party (debate order), then «Verificador independiente», then «Sin atribuir» |
| `POST` | `/api/debates/{id}/external-sources/{source_id}/promote` | `{confirm: true, party_id?}` -> `201` local document (see [Promoting an external source](#promoting-an-external-source)); `400` without `confirm: true`; `404` unknown debate or source; `409` already promoted (`detail.type` `already_promoted`, `document_id`) or same content as another document (`duplicate`); `422` unknown or inactive party; `200` persisted ingestion failure; `503` knowledge unavailable |
| `GET` | `/api/settings` | `{application, debate_defaults}`: every whitelisted setting (see [Application settings](#application-settings)) |
| `PATCH` | `/api/settings` | `{key: value, ...}`, all or none -> `200` like `GET`; `422` (`loc ['body', key]`, Spanish `msg`) for an unknown or non-whitelisted key (`unknown_setting`), an environment-locked key (`locked_by_env`) or an invalid value |
| `DELETE` | `/api/settings/{key}` | Drop the stored override (back to the built-in default) -> `200` like `GET`; `404` unknown key; `409` set by the environment |

### Application settings

Phase 6 (`agora.settings_store`). The settings page overrides
non-sensitive defaults without editing `.env`, through the same
pydantic models: there is no second configuration system.

- **Registry** (`settings_store.registry.REGISTRY`): a whitelist of
  `Settings` fields (group `application`: default and role models,
  coordinator, memory, repetition, parallel calls, retrieval, web
  search limits (section `search`: per debate, per intervention,
  results, excerpt and query sizes, timeout, retries), log level and
  JSON console; `search_provider` stays `.env`-only like the other
  backends) and `DebateConfig` fields (group `debate_defaults`:
  words, budget, fact-checking, recent memory, memory summaries,
  parallel openings, pause after each intervention). Each entry has a
  Spanish `label`/`description`, a `section`, and takes its type,
  bounds and choices from the pydantic field itself (model ids from the
  catalog). Credentials, paths, backends and secret-like keys (`key`,
  `secret`, `token`, `password`, `credential`) are never registered.
- **Precedence**, per entry (`source`): an explicit environment
  variable or `.env` value wins (`env`, `locked_by_env`, read-only);
  else the stored override (`override`, table `app_settings`, migration
  26); else the built-in default (`default`). `.env` is never written.
- **Application**: every `application` entry is read at startup
  (`SettingsStore.load` builds the running `Settings` with the
  overrides, validated as a whole, and logging is reconfigured if they
  change it), so it is `requires_restart`; a change is stored and
  reported as `pending_restart` until the next start. Stored overrides
  that no longer validate are ignored at startup, never fatal.
- **New-debate defaults** apply at once: `GET /api/debates/defaults`
  and `POST /api/debates` use them for omitted fields. A words default
  the chosen model does not allow falls back to that model's
  `default_words`; a budget default is at most `AGORA_MAX_BUDGET_EUR`.
- **Validation**: values go through the field's own constraints, plus
  the cross-field checks of `Settings` and the default model's word
  range; errors are Spanish (`Debe ser mayor o igual que 1.`).
- **Entry** (`SettingEntryOut`): `key`, `group`, `section`, `label`,
  `description`, `type` (`boolean`, `integer`, `number`, `decimal` as a
  string, `choice`, `model`, `string`), `nullable`, `value`, `default`,
  `source`, `locked_by_env`, `requires_restart`, `pending_restart`,
  `minimum`/`maximum`/`exclusive_minimum`/`exclusive_maximum`,
  `choices`.
- **Extending** (e.g. web search provider settings): add the
  constrained field to `Settings` and one `define(...)` entry to the
  registry; secrets stay in `.env` only.

### Debate history

Phase 6. Every debate has a `title` (migration 24), returned by every
REST debate (`DebateOut.title`): `Debate DD/MM/YYYY HH:MM` of its local
creation time by default (`debate.models.default_title`), renamed with
`PATCH`. `GET /api/debates` (`SqliteDebateRepository.list_history`)
only reads: it and `GET /api/debates/{id}` never start or resume a
debate. Per-debate aggregates are computed in SQL, so a page costs a
fixed number of queries:

- `q`: substring of the title or the question, ignoring case
  (Unicode `casefold`, no wildcards). `party_id`: debates where every
  listed party takes part. `status`: any of the listed statuses.
  `created_from`/`created_to`: inclusive days of `created_at` in the
  machine's local time, like the default title.
- Entry: `id`, `title`, `question`, `party_ids`, `parties` (`id`,
  `name`, `null` for a party no longer stored), `created_at`, `status`,
  `status_reason`, `completed_rounds` (`completed` rounds),
  `intervention_count` (party turns; moderator rows excluded),
  `total_cost_eur` (every ledger row, summed exactly, like
  `costs.total_eur`), `duration_seconds` and `model` (resolved: the
  server default when the debate stored none). A blank stored title
  reads as the default title in the entry and in the detail.
- `duration_seconds` is derived, never stored (same rule as the
  analytics): from the first round's `started_at` to the latest round
  `ended_at`; `null` before any round or while any round is open, and
  listed last in both orders. Ties sort by newest creation, then id.

`DELETE` runs one transaction: the `debates` row cascades to every
table owning its rows (interventions and their citations, rounds,
claims and evidence, verifications and attempts, corrections, costs,
budget changes, commands, questions, challenges, summaries, flags,
retrieval logs, trace events) plus the `debate_event_sequences` high
water, which has no foreign key; the LangGraph checkpoint (thread id =
debate id) is deleted after the commit (`DebateRunner.forget`), best
effort: a failure is logged as a warning and the request still returns
`204`; the thread is retried on the next deletion (in memory, so a
restart in between leaves it unreachable in the checkpoint database).
`DebateRunner.delete` makes deletion and launches (`start`, `resume`,
verification decisions) mutually exclusive: a debate with a run (being
prepared included) is refused with `409`, and a launch arriving during
the deletion waits for it, then fails as `debate_not_found` when the
debate is gone.
Documents, parties, shared caches and other debates stay. Only
`created`, `stopped`, `finished` and `failed` debates without a live
run are deleted: paused, interrupted and awaiting-verification ones
keep a resumable checkpoint and must be stopped first.

`POST …/duplicate` copies the question, the ordered parties and the
stored config (never memory, interventions, verifications or costs)
through the same validation as `POST /api/debates`, with a new default
title.

### Historical detail

A stopped debate is inspected with read-only endpoints that never call
an LLM nor resume it (`tests/api/test_historical_detail.py`): the
transcript, moderator messages and topic changes (`kind`) with their
citations, corrections and repetition flags in `GET /api/debates/{id}`
`interventions`; fact-checking results (`verifications[].findings`,
whose `status` / `resolution` give corrections and the unresolved
contradictions), directed questions and budget changes in the same
detail; challenges and responses in `…/challenges`; the cost breakdown
in `costs`, `…/analytics`; operational diagnostics in `…/diagnostics`.

### Export

`GET /api/debates/{id}/export` (`api.routes.exports`, `agora.export`)
builds the document from the same read models, with no LLM call and no
write: `export.service.export_debate` reads `load_debate_detail`,
`load_challenges`, the debate analytics (`analytics.debate_analytics`) and
the cited documents still stored; `export.document.build_export` and
`export.markdown.render_markdown` are pure. Only ended debates export:
`stopped` (D2), legacy `finished` and `failed` (none can resume); a
debate with a live run is refused like any other status (`409`).

- JSON (`DebateExport`, English identifiers): `schema_version` (`1`),
  `generated_at`, `disclaimer`, `debate` (`DebateOut`, its stored
  config only: no settings, environment value or credential is read),
  `debate_model`, `parties`, `models` (role, model, provider and calls
  per ledger `purpose`), `rounds`, `timeline` (every intervention in
  `sequence` order, same shape as the detail), `challenges`,
  `directed_questions`, `budget_changes`, `verifications`,
  `corrections`, `unresolved_contradictions` (`contradicted` and not
  `corrected`, in completed verifications), `sources`, `costs`
  (exactly `GET /api/debates/{id}/analytics`) and `timestamps`.
- Markdown: the same content with Spanish headings (`Configuración`,
  `Partidos participantes`, `Modelos utilizados`, `Transcripción`,
  `Retos y respuestas`, `Verificación de hechos`, `Correcciones`,
  `Contradicciones sin resolver`, `Fuentes`, `Uso de tokens y costes`,
  `Marcas de tiempo`) under the `DebateNotice` disclaimer (spokespersons
  are AI-simulated, not official party positions).
- Traceability: citations persist `document_id`, `chunk_id`,
  `filename`, `page`, `section` and `excerpt`
  (`intervention_citations`, no foreign key) plus a snapshot of the
  document's `source_title`, `effective_date`, `publication_date` and
  `document_version` taken in the insert statement (migration 25);
  verification evidence also snapshots `party_id`, `publication_date`
  and `document_version`. A source whose document was removed stays
  listed with `available: false` (Markdown: `(documento eliminado)`)
  and that persisted metadata. The REST citation shape
  (`CitationOut`) is unchanged: the snapshot only feeds `sources`.
- The filename is an ASCII slug of the title (`debate` when empty, at
  most 80 characters).

### Usage and cost analytics

Read-only, computed on each request from persisted records
(`agora.analytics`, adapter `persistence/sqlite/analytics_repository.py`).
No LLM call, no write.

- `GET /api/analytics`: spend, tokens and calls over every debate;
  cost by provider/model and by role (call `purpose`); average cost and
  duration over completed debates (`stopped`, legacy `finished`).
- `GET /api/debates/{id}/analytics`: cost by party, role and round;
  accounting; latency; retrieval, verification-cache and coordination
  metrics.

Semantics:

- One ledger row per LLM call, updated in place from `pending`, so sums
  never double count. Budget holds live only in `BudgetGuard` memory and
  are never added. A retry is a new call; a cache hit has no row.
- `reported_*` = rows whose usage the provider reported (`actual`),
  priced with Agora's price table; `null` when none reported.
  `estimated_*` = `estimated`, `incomplete` and `pending` rows (worst
  case or conservative estimate). Missing usage is counted in
  `calls_without_reported_usage`, never invented.
- `failed_or_cancelled_calls` = `incomplete` rows; the ledger does not
  split failed from cancelled.
- Duration = first round start to last round end; `null` while any
  round is open or when there are no rounds. Never stored (D4).
- Retrieval latency, passages and empty queries come from
  `retrieval_logs`. Cache rates, verdicts and speaker selections come
  from the fail-safe trace (lost events are not counted). Rates are
  `null` without a denominator.
- Verification cache hit rate = cached verdicts / `claims_verified`.
- Web search is kept apart: `usage`, `by_model`, `by_party` and
  `by_round` are LLM-only, `search` sums the search rows, `by_role`
  includes purpose `search`, and `total_cost_eur` is both (see
  [Web search](#web-search)).
- `unavailable[]` lists metrics with no persisted source:
  `provider_billed_cost`, `failed_vs_cancelled_split`.

### Moderator diagnostics

`GET /api/debates/{id}/diagnostics` (Phase 5, `DebateDiagnosticsOut`,
built by `api.queries.load_diagnostics`) returns `debate_id`; `usage`
(per agent and purpose: `system_agent`, `calls`, `incomplete_calls`,
`prompt_tokens`, `completion_tokens`, `cost_eur` decimal string,
`avg_latency_ms`); `by_purpose` and `total` (same counters summed);
`caches` (the five `CacheCounters`); `decisions`, the latest `limit`
(50) coordinator decisions, oldest first (`id`, `ts`, `round_number`,
`sequence`, `selected`, `reason`, `rule`, `eligible`, `deferred`,
`ambiguity_signals`, `llm_called`, `llm_used`, `fallback_reason`,
`note`); and `warnings`, the latest `limit` warning events (`id`, `ts`,
`kind` — `repetition`, `challenge_expired`, `challenge_dropped`,
`challenge_invalid_target`, `coordinator_fallback`, `budget_paused`,
`execution_failed`, `openings_fallback`, `memory_rejected`,
`verification_failed` —, `round_number`, `intervention_id`, `agent_id`,
`reason`, `detail`). Only whitelisted trace fields are copied (strings
cut at 200 characters): never prompts, model output or transcript text.

REST interventions (detail and snapshot) also carry `repetition_flags`
(Phase 5, additive: the `intervention.flagged` payload fields, oldest
first; `[]` for unflagged turns), so badges survive a reload.

`config.fact_check_enabled` (default `true`) is accepted on creation and
returned by the defaults; it only takes effect in documentary mode.
`config.pause_after_each_intervention` (additive; `true` by default on
creation and in the defaults, `false` on the model) enables the automatic
pause above.
`verifications` lists one entry per round verification (empty for older
debates or before the first round ends), with the same shape as the
`round.verified` payload: `round_number`, `status`, `model`, `error`,
`claim_count`, `cost_eur` (decimal string or `null`), `started_at`,
`completed_at` and `findings` (claim, kind, quote, normalized text,
verdict, explanation, uncertainty, `from_cache`, evidence passages). One
serializer (`verification/report.round_report`) builds both, so live and
stored views never diverge.

Phase 3.1 additions (older rows read the defaults of
[Migrations](#migrations)):

| Object | New fields |
|--------|------------|
| Verification | `attempt` (latest), `attempts` (oldest first: `attempt`, `status`, `error`, `cost_eur` of that attempt alone or `null`, `started_at`, `completed_at`); status `skipped`; errors `timeout`, `budget` |
| Finding | `ref`, `round_number`, `flags`, `resolution`, `resolved_by_intervention_id`, `resolved_at` |
| Evidence passage | `publication_date`, `document_version` (snapshot at verification time) |
| Document | `publication_date`, `effective_date`, `document_version`, `source_title`, `metadata_updated_at`, `source_key`, `versions` (`document_id`, `filename`, `publication_date`, `document_version`), `version_ambiguity` |
| Debate | Status `awaiting_verification` |

Phase 4 additions (older rows read the defaults of
[Migrations](#migrations)):

| Object | New fields |
|--------|------------|
| Defaults (`GET /api/debates/defaults`) | `max_budget_cap_eur` (the server cap, `AGORA_MAX_BUDGET_EUR`) |
| Debate detail | `current_topic` (latest topic change, else the question); `budget_changes` (`previous_eur`, `new_eur`, `committed_eur`, `command_id`, `created_at`) |
| Costs | `committed_eur` (`max(ledger, live guard spent + reserved)`; `remaining_eur` = `max_cost_eur - committed_eur`, never negative); `max_budget_cap_eur` |
| Intervention | `message_kind`, `refers_to_intervention_id`, `corrections` (`claim_id`, `ref`, `kind`); kind `topic_change`; moderator rows with `speaker_id 'moderator'` |
| Debate | Status `pausing`; reason `moderator_pause` |

Phase 4.1 additions:

| Object | New fields |
|--------|------------|
| Debate detail | `directed_questions` (oldest first): `id`, `moderator_intervention_id`, `target_party`, `status` (`pending`\|`answered`\|`cancelled`\|`unanswerable`), `response_intervention_id`, `reason` (`debate_stopped`\|`debate_failed`\|`no_turns_left` or `null`), `created_at`, `resolved_at`; `[]` for debates without directed messages |

Phase 4.2 additions:

| Object | New fields |
|--------|------------|
| Debate config (create, detail, defaults) | `model` (`null` for older debates: `AGORA_DEFAULT_MODEL` applies) |

Creation resolves the model (`config.model`, else the default) and
stores it explicitly; omitted words take the model's `default_words`.
Errors (`loc ['body', 'config', field]`): `model` -> «El modelo
seleccionado no está disponible.»; `max_words_per_intervention` ->
«Con <label>, las palabras por intervención deben estar entre <min> y
<max>.». The check lives in the route, not in `DebateConfig`, so stored
configurations outside a range keep loading.

Pending contradictions have no endpoint: they are the findings with
`status == 'contradicted'` and `resolution != 'corrected'` in rounds
whose verification is `completed`.

## WebSocket protocol (`/ws/debates/{id}`)

Every server message: `{type, debate_id, intervention_id, seq, payload}`.
Client messages are the nine moderator commands of the
[Moderator command protocol](#moderator-command-protocol)
(`{type, command_id?, payload?, expected_status?}`). Legacy bare
`{"type":"start"}`, `stop`, `retry_verification` and
`skip_verification` still work and answer rejections with `error`.

| Type | Payload | Notes |
|------|---------|-------|
| `debate.snapshot` | GET detail + `live_intervention` (`null` or started fields + `text`) + `live_interventions` (all of them, by sequence) | Sent once on connect; its `seq` is the cursor. Several live interventions only during parallel openings. |
| `debate.status` | `status`, `reason`, `message` | `message` is Spanish or `null`. |
| `round.started` | `round_number`, `resumed?` | `resumed: true` when a paused or interrupted round is reopened. |
| `round.completed` | `round_number`, `status`, `reason` | `completed` or `cancelled`. |
| `round.verified` | Same as a REST `verifications` entry (incl. `attempt`, `attempts`, finding `ref`/`resolution`/`flags` and evidence dates) | After the round's verification is persisted; also for `failed`, `paused`, `skipped`, `cancelled` and `not_applicable`, and after each retry. Before the next `round.started`. |
| `claim.resolved` | `claim_id`, `ref`, `round_number` (of the claim), `speaker_id`, `resolution`, `resolved_by_intervention_id`, `resolved_at` | After the resolving `intervention.completed`, with that intervention's id. |
| `intervention.started` | `intervention_id`, `party_id`, `acronym`, `display_name`, `round_number`, `sequence`, `kind`, `reason`, `addressed_by`, `selection_note?` | `selection_note` only when the hybrid coordinator chose (see [Hybrid coordinator](#hybrid-coordinator)). |
| `intervention.token` | `text` | Append to that intervention id only. |
| `intervention.completed` | `intervention` | Same shape as REST interventions (incl. `truncated`, `evidence_status`, `citations`, `invalid_citation_markers`) except `event_seq`, which is the envelope `seq`. |
| `intervention.cancelled` | `reason` | Discard the partial text. `moderator_pause` (debate goes `paused`), `moderator_message` (debate stays `running`) or `execution_failed` (a parallel opening whose call failed; it opens later). |
| `correction.recorded` | `intervention_id`, `claim_id`, `ref`, `kind` | Every stored correction row, after any `claim.resolved` of that intervention. |
| `cost.updated` | `total_eur`, `by_agent`, `remaining_eur`, `max_cost_eur`, `actual_eur`, `estimated_eur`, `has_incomplete`, `committed_eur` | Decimal strings; see the call ledger. `committed_eur` = `max(total, guard.committed)`. |
| `budget.updated` | `max_cost_eur`, `previous_eur`, `committed_eur`, `remaining_eur`, `command_id` | After a `set_budget` is stored. |
| `challenge.created` / `challenge.resolved` | A `GET …/challenges` entry | After the commit: a turn's right after its `intervention.completed` (resolved, then created; that payload also lists `challenges`: `id`, `target_agent_id`, `kind`), expiries right after `round.started`, drops right after the topic change, a `repeated_answered` drop right after its turn's `intervention.flagged`; replace by `id`. |
| `intervention.flagged` | `id`, `kind`, `speaker_id`, `compared_intervention_id`, `counterpart_id`, `challenge_id`, `after_topic_change`, `ngram_score`, `embedding_score`, `reason`, `created_at` | A persisted party turn was flagged for repetition (diagnostic; its text never changes), after the turn's own events; `intervention_id` is the flagged turn. |
| `question.updated` | Same shape as a `directed_questions` entry | After the commit of a creation, an answer or a terminal outcome (see [Directed questions](#directed-questions)); replace by `id`. |
| `command.accepted` | `command_id`, `type` | Sender only, `seq: null`, after the effect is persisted. |
| `command.rejected` | `command_id`, `type`, `code`, `message` | Sender only, `seq: null`. Phase 4.1 code: `command_interrupted`. A resent `command_id` replays the stored ack. |
| `error` | `code`, `message` | `seq: null` when replying to a client message. Code `verification_failed` (a round verification awaits a decision) adds `round_number` and `error` (the verification error code). |

| Rule | Behaviour |
|------|-----------|
| Ordering | Live events have `seq` > snapshot cursor; clients ignore `seq <= cursor`. After a restart the new snapshot cursor is above every earlier `seq`. |
| Unknown debate | `error` then close `4404`. |
| Slow client | Close `1013`; the client reconnects for a fresh snapshot. |
| Reconnect | Always yields a fresh snapshot; the client adopts its `seq` as cursor. |
| Disconnect | Only unsubscribes; the debate keeps running. |

## Observability

Local only (`agora.observability`): nothing is sent anywhere.

### Structured logs

`configure_logging(settings)` runs first in the app lifespan (and its
shutdown last). The root logger gets one `DroppingQueueHandler`: the
calling thread copies the record (message formatted, correlation ids
captured, exception rendered) and enqueues it with `put_nowait` on a
queue of `AGORA_LOG_QUEUE_SIZE`; a full queue drops and counts the
record (a `logging.records_dropped` warning reports the count at
shutdown). A `QueueListener` thread writes:

- `<AGORA_LOG_DIR>/agora.log`: JSON lines, rotated at
  `AGORA_LOG_MAX_BYTES` keeping `AGORA_LOG_BACKUP_COUNT` backups;
- stderr: human readable (`… [event=… debate_id=…]`), JSON with
  `AGORA_LOG_JSON_CONSOLE`.

Handler errors are counted and swallowed (never raised, never printed),
so logging can never break a debate. An unusable log directory disables
the file only (warning `logging.file_unavailable`).

A JSON line holds `ts` (ISO UTC), `level`, `logger`, `message`, `event`
(the `extra={'event': …}` name, e.g. `coordinator.decision`,
`debate.failed`, `debate.budget_paused`, `trace.write_failed`), the bound
correlation ids, the other `extra` fields and `exc_type` / `exc`.

Correlation ids (`bind_log_context`, `contextvars`): `debate_id`,
`round_id` (the round number: rounds are keyed by debate and number),
`intervention_id`, `agent_id`, `request_id`, `command_id`,
`llm_call_id`. The runner binds `debate_id` for the whole run task;
asyncio copies the context per task, so ids never leak between debates.

Redaction (`redact`, applied to messages, extra fields and trace
payloads): keys containing `api_key`, `authorization`, `password`,
`secret`, `credential`, `cookie`, or named `token` / `*_token` are
masked (`[REDACTED]`; token *counts* such as `prompt_tokens` stay);
strings lose `sk-…`, `AIza…`, `gh*_…`, `xai-…` keys and `Bearer …`
values. Prompts, passages and interventions are never logged in full:
`content_summary(text)` gives length and a 12-hex sha256, plus a
redacted preview only with `AGORA_LOG_CONTENT=true`.

### LLM call diagnostics

`MeteredLLMClient` is the single choke point, so it logs every call
(logger `agora.llm.calls`, `agora.observability.llm`). The ledger
`call_id` is the `llm_call_id`; it is bound with `debate_id`,
`agent_id`, `intervention_id` and `round_id` while the metered client
works on the call (the whole `complete`; for `stream`, around the metered
steps only, since an async generator cannot hold a context across its
yields).

| Event | Level | When |
|-------|-------|------|
| `llm.call.started` | DEBUG | Worst case reserved, `pending` row written |
| `llm.call.completed` | INFO | Response received (`actual` / `estimated`), with `finish_reason` |
| `llm.call.failed` | WARNING | Error: `error_type` (class name), adapter `provider_error` / `status_code`; never the message |
| `llm.call.timeout` | WARNING | `LLMTimeoutError` / `TimeoutError` |
| `llm.call.cancelled` | INFO | Task cancelled (`reason=cancelled`) or stream closed early (`closed_early`) |
| `llm.cache.hit` | INFO | Answer served from a cache without a call (`cache`: `verification` or `claim_extraction`) |

Fields: `llm_call_id`, `model`, `provider` (the LiteLLM `provider/`
prefix, `unknown` without one), `purpose`, `agent_id`, `debate_id`,
`round_number`, `intervention_id`, `prompt_tokens`,
`completion_tokens`, `estimated_cost_eur` (worst case),
`cost_eur`, `latency_ms`, `attempts` (always 1: the adapters do not
retry; the fact-checker's truncation retry is a separate call and row),
`cache_hit`, `accounting_status`, `pricing_source`. No prompt or reply
text, no keys.

### RAG and verification diagnostics

Phase 5 T8. Neither event ever carries a query, claim, passage or
intervention text.

`rag.retrieval` (INFO, logger `agora.orchestration.grounding`, plus a
`retrieval` trace event with the same compact payload) for every
grounding search, failed ones included: `duration_ms` (wall time of the
lookup), `query_length`, `passages`, `candidates`, `top_score` (best
candidate, even below the floor) and `min_score` (lowest returned),
rounded to 3 decimals, `party_filter` and `party_quota` (reserved
slots), `document_ids` (at most 20), `cache_hit`, `empty_reason` and
`error` (exception class). Empty reasons: `no_index` (no service or the
knowledge runtime failed), `no_documents` (the index matched nothing),
`below_min_score` (every candidate under `AGORA_RETRIEVAL_MIN_SCORE`),
`filtered_out` (good candidates removed by deduplication or the char
budget); `None` with passages or for a blank query. The fact-checker's
own searches are summarized by `verification.round`.

`verification.round` (INFO, logger `agora.orchestration.fact_check`,
plus a `verification` trace event, `agent_id` `fact_checker`) at the end
of every attempt, whatever its outcome: `attempt`, `status`, `error`,
`claims_extracted`, `claims_verifiable`, `claims_verified`, `verdicts`
(counts by status), `evidence_ids` (chunk ids, at most 20),
`verification_cache_hits`, `extraction_cache_hit`, `llm_calls`,
`llm_call_ids` (the fact-checker's calls of the attempt: it passes its
own 32-hex `metadata['llm_call_id']`, which the metered client adopts as
the ledger `call_id`), `latency_ms` and `cost_eur` (the attempt's share
of the ledger). A diagnostics error is logged and never fails the
stage.

`memory.context_built` (T5) already carries the recent count, summary
version and size, excerpts, truncations and the whole context size; T8
fixed the truncation count of the excerpts fallback (a turn left out was
counted twice when it was also long). The summarizer's cost is in
`load_usage_diagnostics(...).summary`.

### Diagnostic trace

`debate_trace_events` (migration 18) is an operational trace, separate
from the immutable transcript: one row per event with `kind`
(`speaker_selected`, `moderator_command`, `challenge`, `topic_changed`,
`retrieval`, `verification`, `memory_updated`, `budget_paused`,
`execution_failed`, `openings_batch`, `repetition`), optional `round_number` / `intervention_id` /
`agent_id`, and a small JSON payload (redacted; strings cut, a payload
over 4 KiB replaced by `{truncated, bytes}`); never transcript text.
`SqliteTraceRepository.list_for_debate` returns a debate's events in
recording order (`id`, AUTOINCREMENT) for reconstruction.
`list_warnings(debate_id, limit=)` selects the events worth the
moderator's attention (repetition flags, expired / dropped / invalid
challenges, coordinator decisions with an `llm_failed:*` or
`llm_rejected:*` fallback, budget pauses, execution failures,
parallel-opening fallbacks, rejected memory summaries and failed
verifications), oldest first.

Written today: `speaker_selected` (select_speaker step: reason,
reserved sequence, `pending_challenges` counts and the coordinator's
decision record, see [Hybrid coordinator](#hybrid-coordinator);
listed by `list_coordinator_decisions`), `challenge`
(`created`, `resolved`, `expired`, `dropped`, `invalid_target`),
`budget_paused` (reason), `execution_failed` (reason, error type; also a
failed parallel opening), `openings_batch` (see
[Parallel openings](#parallel-openings)), `repetition` (kind, scores,
compared turn, reason; see
[Repetition and circularity](#repetition-and-circularity)) and
`memory_updated` (see [Hybrid memory](#hybrid-memory)), `retrieval`
and `verification` (see
[RAG and verification diagnostics](#rag-and-verification-diagnostics)),
and since Phase 6 `moderator_command` and `topic_changed`.

`moderator_command`: one per settled command (outcome, code, ids); a
replayed id adds none. `topic_changed`: bounded topic, intervention id,
dropped challenges. Both are written in the background, in order per
debate, and never delay an ack. Failed retrievals do not count as
retrieval-cache lookups. Sequence gaps are harmless: order and dedupe
use `UNIQUE(debate_id, sequence)`.

Transactions: each run's `TraceRecorder` writes through its **own**
connection (`SqliteTraceRepository.open`, opened lazily on the first
event, closed when the run ends), committing per event, like the event
sequence store. On the run's connection a committing write could commit
or roll back an open `transaction` block, which the transaction rules
forbid; buffering until the run ends would lose the trace of a crash.
WAL serializes it with the run's millisecond `BEGIN IMMEDIATE` blocks; a
1 s busy timeout bounds the wait. Fail-safe: any error (open, insert,
close) is logged as `trace.write_failed`, counted, and the event is
dropped; the debate goes on and the next event reopens the store.

### Diagnostic export

`GET /api/debates/{id}/diagnostics/export` downloads
`<title slug>-diagnostics.json` (`schema_version: 1`) for any status,
read-only, with no LLM call (`observability.diagnostic_export`). It
lists rounds, every trace event with its component and correlation ids,
moderator commands, the LLM ledger and search requests, analytics,
retrieval logs and errors. Credentials, prompts, document, transcript
and topic text and model reasoning are excluded. The UI button
«Exportar diagnóstico» sits in the debate's diagnostics panel.

Trace payloads keep only the known non-text keys of each trace kind
(`ALLOWED_KEYS` in `observability/diagnostic_export.py`); any other key,
and every key of an unknown kind, is dropped at any depth, so a new
payload field stays out of the export until it is allowlisted.

Reliability notes (Phase 6 review):

- Startup recovery: each moderator command a restart settles records
  one `moderator_command` event with `recovered: true`; a replay records
  none.
- WebSocket: acks and the events they confirm have no fixed order on
  the socket (two tasks send them); clients match acks by `command_id`.
- Markdown export: stored and external text (titles, publishers,
  excerpts, filenames, quotes) is shown as text, with Markdown markup
  escaped; intervention content is rendered as written.
- Fact-check web search queries never carry citation markers (`[F1]`,
  `[W1]`).

## Settings

All settings are environment variables (or `.env`, never committed).

| Variable | Default | Meaning |
|----------|---------|---------|
| `AGORA_DATA_DIR` | `data` | Holds `agora.db` (app) and `checkpoints.db` (LangGraph). |
| `AGORA_LOG_LEVEL` | `INFO` | Logging level. |
| `AGORA_LOG_DIR` | `<data_dir>/logs` | Directory of the rotated JSON-lines log `agora.log`. |
| `AGORA_LOG_MAX_BYTES` | `10485760` | Rotation size of the log file (≥ 1024). |
| `AGORA_LOG_BACKUP_COUNT` | `5` | Rotated files kept (1–100). |
| `AGORA_LOG_JSON_CONSOLE` | `false` | `true` writes JSON lines to the console too. |
| `AGORA_LOG_CONTENT` | `false` | `true` adds redacted previews of prompts/passages to logs (length + hash only by default). |
| `AGORA_LOG_QUEUE_SIZE` | `10000` | Records waiting for the log writer thread; a full queue drops (and counts) new ones. |
| `AGORA_LLM_BACKEND` | `fake` | `fake` (no keys, no network; offers only `fake/debate`) or `litellm` (offers the curated Gemini profiles). |
| `AGORA_DEFAULT_MODEL` | `fake/debate` | Default debate model (the default of `GET /api/models`, listed first when the backend does not offer it); used by debates stored without a model. |
| `AGORA_LLM_TIMEOUT_SECONDS` | `60.0` | Per-call timeout. |
| `AGORA_LLM_TEMPERATURE` | `0.7` | Sampling temperature of speaker turns, every catalog model included (the fact-checker uses `0.0`). |
| `AGORA_FACT_CHECK_MODEL` | unset | Fact-checker model for every debate; unset uses each debate's model. |
| `AGORA_COORDINATOR_MODEL` | unset | Model of the hybrid coordinator (Phase 5); unset uses each debate's model. |
| `AGORA_SUMMARY_MODEL` | unset | Model of the memory summarizer (Phase 5); unset uses each debate's model. |
| `AGORA_CLAIM_EXTRACTION_MODEL` | unset | Model of the fact-checker's claim extractor (Phase 5 T8); unset uses the fact-check model, then each debate's model. |
| `AGORA_MEMORY_SUMMARY_BATCH` | `4` | Older party turns (1–50) that must accumulate since the last summary version before the summarizer runs. |
| `AGORA_MEMORY_SUMMARY_MAX_CHARS` | `2000` | Rendered size limit (200–20000) of the memory summary, also the budget of the fallback excerpts. |
| `AGORA_MEMORY_SUMMARY_TIMEOUT_SECONDS` | `20.0` | Timeout (> 0, ≤ 300) of one summarizer call; exceeding it rejects that version. |
| `AGORA_MAX_PARALLEL_LLM_CALLS` | `3` | Opening statements streaming at once (1–16) when a debate's `parallel_openings` is on. |
| `AGORA_REPETITION_DETECTION_ENABLED` | `true` | Checks every party turn for repetition and circularity (no LLM call); `false` flags nothing. |
| `AGORA_REPETITION_SIMILARITY_THRESHOLD` | `0.94` | Local embedding cosine (0–1) at which two turns are near duplicates (calibrated for e5-small, see [Repetition and circularity](#repetition-and-circularity)). |
| `AGORA_REPETITION_NGRAM_THRESHOLD` | `0.5` | Word 3-gram Jaccard (> 0, ≤ 1) at which two turns are near duplicates. |
| `AGORA_CHALLENGE_EXPIRY_ROUNDS` | `2` | A pending challenge expires when this many rounds started after its own (1–50). |
| `AGORA_MAX_PAIR_EXCHANGES` | `2` | Consecutive challenge answers between the same two parties before the coordinator defers to balance (1–50). |
| `AGORA_HYBRID_COORDINATION_ENABLED` | `true` | Lets the coordinator model break real balance ties; `false` keeps every turn deterministic. |
| `AGORA_COORDINATOR_TIMEOUT_SECONDS` | `8.0` | Timeout (> 0, ≤ 120) of one coordinator call; exceeding it keeps the deterministic choice. |
| `AGORA_COORDINATOR_MAX_CALLS_PER_ROUND` | `2` | Coordinator LLM calls allowed per round (0–50; 0 never calls). |
| `AGORA_FACT_CHECK_TIMEOUT_SECONDS` | `120.0` | Wall-clock limit (> 0) of one round verification, every call included (a truncation retry too); exceeding it fails the round with error `timeout`. |
| `AGORA_FAKE_STREAM_DELAY_SECONDS` | `0.0` | Delay between fake tokens (makes streaming visible). |
| `AGORA_USD_TO_EUR_RATE` | `0.92` | Manually maintained conversion rate. |
| `AGORA_MAX_BUDGET_EUR` | `100` | Highest `max_cost_eur` a `set_budget` command may set (`Decimal` > 0); exposed as `max_budget_cap_eur`. Listed in `.env.example` since Phase 4.1. |
| `AGORA_FAKE_PRICE_USD_PER_1K_TOKENS` | `0` | Price of `fake/*` models. |
| `AGORA_WORDS_TO_TOKENS_FACTOR` | `1.6` | Tokens per Spanish word for `max_tokens`. |
| `AGORA_MAX_TOKENS_HEADROOM_FACTOR` | `1.25` | Extra `max_tokens` (≥ 1) so the provider never cuts before the word limiter. |
| `AGORA_PRICE_OVERRIDES_USD_PER_1K_TOKENS` | `{}` | JSON: model -> `[input, output]` USD per 1k tokens. |
| `AGORA_EMBEDDING_BACKEND` | `sentence_transformers` | Or `hashing` (deterministic, dev/test only). |
| `AGORA_EMBEDDING_MODEL` | `intfloat/multilingual-e5-small` | Local sentence-transformers model. |
| `AGORA_EMBEDDING_LOCAL_FILES_ONLY` | `false` | `true` forbids hub downloads. |
| `AGORA_EMBEDDING_DEVICE` / `_BATCH_SIZE` | `cpu` / `32` | Torch device and encode batch. |
| `AGORA_HASHING_EMBEDDING_DIMENSION` | `256` | Hashing backend vector size. |
| `AGORA_MAX_UPLOAD_BYTES` | `20971520` | Upload limit. |
| `AGORA_CHUNK_SIZE` / `_OVERLAP` | `1000` / `150` | Chunk characters and overlap. |
| `AGORA_RETRIEVAL_TOP_K` | `6` | Passages per turn, at most. |
| `AGORA_RETRIEVAL_MIN_SCORE` | `0.82` | Cosine floor (see [Threshold calibration](#threshold-calibration)). |
| `AGORA_RETRIEVAL_MAX_CONTEXT_CHARS` | `4000` | Evidence budget per turn (≥ chunk size). |
| `AGORA_RETRIEVAL_OWN_PARTY_SHARE` | `0.5` | Share of `top_k` (rounded up) and of the character budget reserved for the speaker's party in documentary turns (0–1; `0` disables). |
| `AGORA_SEARCH_PROVIDER` | `none` | Web search capability: `none` (no adapter, no path to the web), `fake` (deterministic fake provider) or `perplexity` (Perplexity Search API, real paid requests). Replaces the obsolete `AGORA_WEB_SEARCH_ENABLED`, now ignored. |
| `AGORA_SEARCH_API_KEY` | unset | Perplexity API key, required when `AGORA_SEARCH_PROVIDER=perplexity`; `.env`-only secret, never logged nor exposed. |
| `AGORA_SEARCH_MAX_PER_DEBATE` / `_MAX_PER_INTERVENTION` | `10` / `2` | Launched searches per debate (0–200) and per intervention or claim (0–20). |
| `AGORA_SEARCH_MAX_RESULTS` | `5` | Sources kept per search (1–20). |
| `AGORA_SEARCH_MAX_EXCERPT_CHARS` / `_MAX_QUERY_CHARS` | `800` / `200` | Excerpt (100–4000) and query (20–500) size limits. |
| `AGORA_SEARCH_TIMEOUT_SECONDS` | `10.0` | Per request (> 0, ≤ 60). |
| `AGORA_SEARCH_MAX_RETRIES` / `_RETRY_BACKOFF_SECONDS` | `2` / `0.5` | Retries of retryable failures (0–5) and the first backoff (doubles). |
| `AGORA_SEARCH_FAKE_PRICE_USD_PER_REQUEST` | `0.005` | Fixed price of the fake provider, reserved on the debate budget. |

Derived paths under `AGORA_DATA_DIR`: `models/` (model cache),
`qdrant/` (vector store), `documents/` (read-only managed copies),
`logs/` (unless `AGORA_LOG_DIR` is set). The application settings page
stores its overrides in `agora.db` (table `app_settings`); an explicit
environment value always wins (see
[Application settings](#application-settings)).

Provider keys for `litellm` (e.g. `OPENAI_API_KEY`) are read by litellm
from the environment.

Per-debate settings (`DebateConfig`). There is no round or turn
limit: the moderator ends rounds with `end_round` and the debate with
`stop`.

| Field | Default | Rule |
|-------|---------|------|
| `max_words_per_intervention` | `300` | 20–2000 and within the chosen model's range at creation |
| `max_cost_eur` | `1.0` | > 0; `set_budget` may raise it up to `AGORA_MAX_BUDGET_EUR` |
| `model` | default model | One of `GET /api/models` |
| `fact_check_enabled` | `true` | Independent verification after each round |
| `memory_recent_interventions` | `10` | ≥ 1 turns in full in each prompt |
| `memory_summary_enabled` | `true` | Incremental summary of older turns |
| `parallel_openings` | `true` | Round-1 openings at once |
| `pause_after_each_intervention` | `true` for new debates | The model and stored configs default to `false`, so they never start pausing |
| `web_search_enabled` | `false` | Accepted only when `AGORA_SEARCH_PROVIDER` is not `none` (`422` otherwise) |

Omitted fields take the new-debate defaults of the settings page. Keys
retired from stored configs (`rounds`, `max_interventions_per_round`,
`max_intervention_tokens`, `grounding_mode`) are ignored on load; the
API rejects them as unknown `config` keys.

## Factual integrity

| Rule | Behaviour |
|------|-----------|
| Participants | Real parties with simulated spokespeople named after the party; never a real politician. Historical debates may show legacy fictional parties (`is_fictional`). |
| Positions | Never invented: only documents associated with the party back its position (see [Political accuracy](#political-accuracy)). |
| Documentary | Every debate: only passages retrieved for that turn may be cited; claims without them are marked `[sin verificar]`; the UI shows the evidence status per intervention and a notice that the spokespersons are simulated and their statements are not official party positions. |
| Citation validation | Per intervention (`evidence_status`): a valid `[Fn]` marker proves the passage was retrieved for that turn, not that the claim is true. |
| Factual verification | Per round (Phase 3): extracted claims are assessed against the corpus by the independent fact-checker (see [Fact-checking](#fact-checking)). Party programs prove declared positions, not effects. Rounds with `fact_check_enabled = false` are `not_applicable`, never "verified"; `skipped` rounds read «Continuada sin verificación», never "verified". |
| Web search | Off unless `AGORA_SEARCH_PROVIDER` configures a provider and the debate enables `web_search_enabled`; external sources are untrusted, traceable and stored apart from the corpus (see [Web search](#web-search)). |

## Frontend

Vite + React + strict TypeScript, Spanish UI copy, container/presentational
split. No state library: a pure reducer plus a WebSocket hook.

| Path | Role |
|------|------|
| `src/api/` | DTO types, REST client (`ApiError` with Spanish messages), `formatEur` |
| `src/debate/protocol.ts` | WebSocket events as a discriminated union; `CommandRequest` (the nine commands), `ClientCommand`, `newCommandId()` |
| `src/debate/debateReducer.ts` | Pure: snapshot reset, `seq` cursor, live text keyed by intervention id, error clearing, `pendingCommands` settled by acks |
| `src/debate/useDebateSocket.ts` | One live socket, dispatches events, one `send(request)` for every moderator command (returns the command id or `null`), bounded reconnect |
| `src/debate/controls.ts` | Pure: control availability per status, pending lifecycle/decision commands, budget input validation |
| `src/debate/alerts.ts` | Pure classification of connection, blocking and noncritical alerts |
| `src/debate/views.ts` | Pure: resolves verification parties (claim, target, evidence) to name, handle and color; the awaiting verification; `contradictionViews` |
| `src/ui/documentMetadata.ts` | Pure: document date/version labels and the changed-fields PATCH body |
| `src/components/` | `PendingReplies`, `DiagnosticsPanel` (Phase 5), `DebateNotice` (simulated-statements disclaimer), `PartySelector`, `DebateSetupForm` (fact-check toggle), `DebateStatusBar`, `InterventionList`, `InterventionCard` (citation-validation badge, `[sin verificar]` marks, marker chips), `CitationList` (on-demand passages), `RoundVerificationPanel` (incl. decision controls), `PendingContradictions`, `DocumentUploadForm`, `DocumentList`, `DocumentMetadataForm`, `ModeratorControls` (Phase 4 panel; replaces `StopButton`), `ModeratorEntry` (`ModeratorMessageCard`, `TopicDivider`) |
| `src/containers/` | `DebateSetupContainer` (loads parties + defaults, posts), `DebateContainer` (socket; sends `start` once for a `created` debate opened from the new-debate form, never for one opened from the history), `DocumentsContainer` (upload/list/reindex/delete), `DiagnosticsContainer` (Phase 5; «Exportar diagnóstico»), Phase 6 `HistoryContainer`, `AnalyticsContainer`, `SettingsContainer`, `ExternalSourcesContainer` |
| Phase 6 components | `AppNav`, `HistoryFilters`, `HistoryList` (with `HistoryPager`), `AnalyticsViews`, `SettingsForm`, `ConfirmDialog`, `ExternalCitationList`, `ExternalSourceList` |

### Verification panel

| Piece | Behaviour |
|-------|-----------|
| State | `round.verified` is part of the event union; the reducer loads `verifications` from the snapshot (`?? []` for older payloads), upserts by `round_number` and keeps them sorted; replays are dropped by the `seq` cursor. |
| Panel | «Verificación independiente · Ronda N» after the round's interventions: round status, the note that a valid citation does not mean a supported claim, then one finding per claim (kind, quote, normalized text when different, verdict, uncertainty, explanation). |
| Evidence | Opens on demand with a button (`aria-expanded`/`aria-controls`); each passage shows its file, party and relation. |
| Anchors | Findings link to `#intervention-<id>`; intervention cards carry that id. |
| Neutral | No per-party scores, counts or rankings. Verdict colors are fixed status colors (never party colors) with text and border style. |
| Statuses | Failure codes map to Spanish reasons (unknown ones read `Motivo: …`); `not_applicable` reads «No aplica: verificación desactivada». |
| Labels | The intervention badge reads «Validación de citas: …», kept apart from the verdicts. |
| Setup | «Verificación de hechos» (`fact_check_enabled`), «Búsqueda web externa (opcional)» (`web_search_enabled`, disabled with an explanation unless `web_search_available`), «Intervenciones recientes en memoria», «Resúmenes de memoria», «Aperturas en paralelo», «Pausar automáticamente tras cada intervención (para poder leer)» (checked by default) and «Modelo», all initialized from `GET /api/debates/defaults`. |
| Findings (3.1) | Each finding shows its `ref` (anchor `#finding-<claim_id>`), its resolution, temporal flags («Conflicto temporal entre versiones», «Fuente sin fecha», «Existen otras versiones de la fuente — revisar») and each passage's date and version snapshot. `skipped` reads «Continuada sin verificación». |

### External sources in the UI

| Piece | Behaviour |
|-------|-----------|
| Intervention | `external_citations` render in their own «Fuentes externas (búsqueda web)» block (`ExternalCitationList`), never inside the local «Fuentes citadas»: title link (`target="_blank"`, `rel="noopener noreferrer nofollow"`; the URL when untitled), publisher, Spanish source kind, «Publicado el DD/MM/AAAA» or «Fecha no disponible», «Consultado el …» and the excerpt. `ui/richText.ts` tokenizes `[Wn]` (`externalRef`); a marker cited in the turn links to its item (`<intervention anchor>-ext-Wn`), any other stays plain text. |
| Verification | Evidence lists local passages («Documento local») then `external_evidence` («Fuente externa», same summary and relation); the `external_only` flag reads «Basado solo en fuentes externas». |
| Status bar | «Búsqueda web: activada/desactivada» from the debate's `web_search_enabled`. |
| Debate sources | Web search debates show «Fuentes externas del debate» (`ExternalSourcesContainer`, reloaded when costs move): each source has «Añadir al corpus local», which opens `ConfirmDialog` (states that Agora does not download the page; optional «Partido (opcional)» picker among the participants). Cancel sends nothing; confirm posts `confirm: true`; success reads «Añadida al corpus local»; a `409` shows the server message; other errors stay in the dialog. |
| Documents | A `web` document shows the «Origen: búsqueda web» badge (URL in its title). |

### Navigation, history, analytics and settings (Phase 6)

| Piece | Behaviour |
|-------|-----------|
| Navigation | `AppNav` («Secciones»): «Nuevo debate», «Debate activo», «Historial», «Documentos», «Analítica», «Configuración». The active debate stays mounted while another section is shown. |
| History | «Historial de debates»: «Buscar por título o tema», party filter (debates where all selected parties take part), «Estado», «Creado desde»/«Creado hasta», «Ordenar por» (creation date, duration, cost) and «Orden»; pages with «Anterior»/«Siguiente». Each entry shows parties, creation, status, completed rounds, interventions, cost, duration and model, with «Abrir», «Renombrar», «Duplicar configuración», «Exportar Markdown» / «Exportar JSON» (ended debates only) and «Eliminar» behind the «¿Eliminar el debate?» `ConfirmDialog`. Opening a debate is read-only: it never starts nor resumes it. |
| Analytics | «Analítica»: «Resumen global» (`GET /api/analytics`) and, for the debate picked in «Debate», «Analítica del debate». Metrics without a source read «No disponible». |
| Settings | «Configuración»: groups «Aplicación» and «Valores por defecto de los debates nuevos». Each entry shows its source («Por defecto», «Personalizado», «Fijado en .env»), «Requiere reiniciar» / «Pendiente de reinicio» markers and «Restablecer valor por defecto»; entries fixed by `.env` are read-only. Credentials never appear. |

### Verification decision controls

| Piece | Behaviour |
|-------|-----------|
| Where | In the `RoundVerificationPanel` of the awaiting round: the latest `failed`/`paused` verification while the debate is `awaiting_verification`. |
| Content | The reason, «Intento actual», the attempts history (status, reason, cost or «coste desconocido»). |
| Actions | «Reintentar verificación» and «Continuar sin verificar» (the latter with an inline confirmation). |
| No double submit | A decision is a moderator command: pending until its ack (see [Moderator controls](#moderator-controls)). |
| Not queued | While disconnected a decision is reported as not sent (`decision_not_sent` connection alert). |
| Status | The `verification_failed` error event is not an alert: the status bar explains the state. `awaiting_verification` is not terminal, so the socket keeps reconnecting. |

### Pending contradictions

«Contradicciones pendientes» is a collapsible section above the
interventions, shown only when the debate has verifications. It is
derived by `contradictionViews`: `contradicted` findings of `completed`
rounds; `corrected` ones sit under «Ver rectificadas». No counts per
party. `claim.resolved` updates the finding by claim id (idempotent).

New interventions carry no markers: their `corrections` render as chips
«Rectificación de V-…» / «Reconocimiento de V-…» under the unchanged
content, linking to `#finding-<claim_id>`; live `claim.resolved` and
`correction.recorded` add them once per intervention and claim. In
historical rows, `[RECTIFICO V-…]` / `[RECONOZCO V-…]` markers still in
the content become chips («Rectificación V-…» / «Reconocimiento V-…»,
raw marker in `title`, `richText.ts`); a correction whose marker is in
the content is not repeated.

### Moderator controls

**One «Moderación» panel (`ModeratorControls`, pure rules in
`debate/controls.ts`) sends every command through the same
command/ack path.** It is hidden for terminal debates.

| Control | Available when (mirrors the server) |
|---------|-------------------------------------|
| «Pausar» | `running` |
| «Reanudar» | `paused`, or `interrupted` without `checkpoint_mismatch` |
| «Detener debate» | Non-terminal except `created`; needs «Confirmar: detener debate» (distinct from pause) |
| Message («Mensaje del moderador», «Destinatario»: Todos or a participating party, «Tipo de mensaje») | Non-terminal except `created` |
| «Nuevo tema» | Non-terminal except `created` |
| Budget («Nuevo presupuesto máximo (€)») | Non-terminal |

| Rule | Behaviour |
|------|-----------|
| Command ids | `crypto.randomUUID`, fallback `c-<time>-<random>` |
| `expected_status` | Only on state changes (start, stop, pause, resume, retry/skip); messages, topic and budget carry none |
| Pending | `pendingCommands` by id, settled only by its own ack (never by a status change); lifecycle buttons wait while any lifecycle command is pending; inputs are kept until accepted |
| Outcome | Rejected → `error` notice with the server's Spanish message; accepted → «Confirmado por el servidor: …»; a snapshot drops pending commands and reports them as unknown («Se perdió la conexión antes de confirmar …»); an ack for an id not pending is ignored |
| Not queued | While disconnected: `stop_not_sent`, `decision_not_sent` or `command_not_sent` connection alert |
| Announce | One `role="status"` line for pending, accepted and unknown outcomes |
| Budget validation | `validateBudgetInput(raw, committed, cap)`: > 0, ≤ 4 decimals (comma or dot), ≥ `costs.committed_eur ?? total_eur`, ≤ `max_budget_cap_eur` when known (older servers: left to the server) |

| Display | Behaviour |
|---------|-----------|
| Moderator rows | `interventionViews` → `TranscriptView` (`party` \| `moderator` \| `topic`); `ModeratorMessageCard`: neutral dashed card «Moderador», kind label, recipient chip «→ Partido» with text, link to the referenced intervention |
| Topic changes | Inline «Nuevo tema: …» divider (`TopicDivider`) |
| Status bar | `Pausando…`, `moderator_pause` and `auto_pause` reasons (the latter points to «Reanudar», which is highlighted), resume hint for `interrupted`, «Presupuesto restante», «Interviene» (speaking party), «Tema actual» (only when it differs from the question) |
| Live state | `budget.updated` updates `costs`, `debate.config` and `budgetChanges`; `currentTopic` from `current_topic` and live `topic_change` rows; snapshot interventions deduplicated by id |
| Directed questions (4.1) | Reducer `directedQuestions`: the snapshot replaces, `question.updated` upserts by id (`seq` cursor), ordered by `created_at`, id. Under each directed message card (`debate/questions.ts`, `ModeratorEntry`): «Pendiente de respuesta», «Respondida · Ver respuesta» (link to the answer), «Cancelada: …» with the reason, «Sin respuesta posible con los límites actuales del debate»; an unknown status shows no line (never a code). «Preguntas pendientes: N» in the panel. |
| New rejections (4.1) | `command_interrupted` shows the server's Spanish message like any `command.rejected` |

### Document metadata

| Piece | Behaviour |
|-------|-----------|
| List | «Publicación» (or a distinct «Fecha desconocida»), vigencia, versión, fuente. |
| Versions | «Versiones de esta fuente: …» merges the document into its siblings in the backend order and states that the order does not say which is right; an ambiguity warning when `version_ambiguity`. |
| Upload | Sends only non-blank metadata fields. |
| Edit | «Editar fechas y versión» opens an inline form that PATCHes only the changed fields (emptied -> `null`) and shows `422` messages per field (`ApiError.fieldErrors`). |
| Refresh | The list reloads after an upload or edit that involves sibling versions. |

### Direct challenges, repetition and diagnostics (Phase 5)

| Piece | Behaviour |
|-------|-----------|
| Challenges state | Not in the snapshot: `DebateContainer` fetches `GET …/challenges` on every (re)connect (`challengesLoaded`, ignored for another debate); `challenge.created` / `challenge.resolved` upsert by id; a settled challenge is never replaced by a loaded `pending` copy; a snapshot of the same debate keeps them. |
| Challenge chips | `InterventionCard` lists the challenges a turn raised («Interpelaciones»): kind label (Reto, Pregunta, Aclaración, Petición de réplica) + the target's `@HANDLE` badge in its party color. A turn that answered challenges shows «Responde a @SIGLAS» linking to the challenging turn. |
| Pending replies | `PendingReplies` («Réplicas pendientes», hidden when empty): who owes a reply to whom, kind and round, linking to the challenge. |
| Repetition badges | REST/snapshot `repetition_flags` plus live `intervention.flagged` (added once per flag id). Discreet badge «Argumento repetido» / «Intercambio circular» / «Reto ya respondido» with a Spanish tooltip built from the flag's structured fields; the text never changes. |
| Selection note | `selection_note` of `intervention.started` shows, muted, on the live card only. |
| Diagnostics | `DiagnosticsContainer` («Diagnóstico», collapsed after the transcript): fetches `GET …/diagnostics` when opened, on «Actualizar» and when `costs.total_eur` changes while open; `DiagnosticsPanel` renders plain tables (usage per agent and purpose with system agents named, totals, caches, latest coordinator decisions with model use / fallback, warnings) and loading / error states. No chart library. |
| Unknown events | The socket parser drops unknown types; the reducer leaves state unchanged for any it does not handle. |

### Party identity in the UI

Colors come only from `Party.color`; no component names a party or a
color.

| Piece | Behaviour |
|-------|-----------|
| `src/ui/partyColor.ts` | Validates `#RRGGBB` (else `#6B7280`), computes WCAG relative luminance and picks black or white text, whichever contrasts more. Every catalog color reaches ≥ 4.5:1 (lowest: PSOE 4.88, neutral 4.83). |
| CSS custom properties | `partyColorVars` sets `--party-color` / `--party-text`; `.party-badge`, `.mention`, `.party-swatch`, `.party-option` and the card accent read them. |
| Never color alone | Every color sits next to the party name or `@HANDLE`; selection uses a checkbox plus a «Turno N» text. |
| Selector | All catalog parties in order: swatch, name, `@HANDLE`; the spokesperson name only when it differs from the party (legacy fictional). |
| Card | Party name as heading, `@HANDLE` badge, colored accent border; a differing (legacy fictional) spokesperson name appears muted. Streaming cards too. |
| Text | `src/ui/richText.ts` tokenizes content: participant `@HANDLE`s become colored `<abbr title="party">` badges (unknown handles stay text), `[sin verificar]` and `[hipotético]` get distinct `<mark>` styles. |
| Elsewhere | Participant badges in the status bar, party badge in the document list, swatch next to the upload party select (options cannot be styled reliably). |
| Layout | Flex-wrap everywhere, no horizontal scroll at 360 px; focus outlines kept. |

### Reconnection

| Rule | Behaviour |
|------|-----------|
| Trigger | Any unexpected close or error. |
| Backoff | 500 ms, doubling, capped at 10 s; 8 attempts, then `lost` with a **Reintentar** button. Deterministic (no jitter). |
| Reset | The attempt counter resets when a snapshot arrives; the connection is `open` only then. |
| One socket | A replaced socket has its listeners removed; its events are ignored. |
| No retry | Unmount or new debate, close `4404`, or a terminal status (`finished`, `stopped`, `failed`). `interrupted` keeps reconnecting since Phase 4 (it can be resumed). |
| State | The fresh snapshot replaces the state; events with `seq <= cursor` are dropped, so no intervention or text is duplicated. |
| `start` | Sent once per mount, only when the socket is open and the snapshot says `created`; never re-sent on reconnect. |
| Commands | Not queued: while disconnected they are reported as not sent (the debate may have changed meanwhile) and cleared by the next snapshot. |

### Errors shown to the moderator

| Kind | Examples | Lifecycle |
|------|----------|-----------|
| Connection | Reconnecting, lost, stop not sent, decision not sent, command not sent | Not dismissable; disappears once a snapshot arrives. |
| Blocking | `debate_not_found` | Not dismissable. |
| Noncritical | `not_running`, `already_running`, `invalid_message`, `not_startable`, `not_awaiting_verification` | **Cerrar**; also cleared by the next status change or snapshot. |
| Command rejected | Any `command.rejected` (`invalid_payload`, `budget_below_committed`, `stale_command`, …) | An `error` notice with the server's Spanish message. |
| State | `pausing`, `paused`, `stopped`, `failed`, `interrupted`, `awaiting_verification` (and its `verification_failed` error) | Not an alert: the status bar always explains it, from the message, the reason or a default text. |

Costs show the confirmed amount first and the estimated part labelled
(`0,0123 € (estimado: 0,0040 €) / 1 €`), plus 'Incluye llamadas
interrumpidas con coste estimado' when `has_incomplete`. Truncated
interventions read 'Intervención recortada al límite de palabras'.

## Known limitations

| Limitation | Impact |
|------------|--------|
| Budget-refused verification | It awaits a decision with the same reason `verification_failed`; only the message and the `error` field (`budget`) tell it apart. Raise the budget first, then retry. |
| Resume precheck is a lower bound | The exact cost of the next call depends on its prompt, so a resume that passes the precheck may pause again (`budget_exhausted`) at its first call. |
| Relaunch after a message skips the precheck | The internal `continue` (after a moderator message cut a turn) does not re-check the budget; the metered client's pre-call guard still refuses an unaffordable call. |
| `checkpoint_mismatch` is final | An `interrupted` debate whose reason contains it cannot be resumed (`not_resumable`); only stop applies. |
| Recovery false negatives | The settle rule only confirms what the persisted status proves: a resume from `interrupted` that was interrupted again, a resume that was paused again, or a retry that failed again settle `command_interrupted` although they took effect once. A crash after a live message settled but before its `continue` relaunch leaves the message `accepted` and the debate `interrupted`. |
| Generic recovery code | A pending command rejected at recovery reports `command_interrupted`, not the specific code its guard would have given. |
| Status reached for another reason | `stop`/`pause` settled at recovery are `accepted` when the debate is `stopped`/`paused`, even if another cause got it there (cosmetic). |
| Waiting on an open transaction | A pause or another writer waits for an open unit of work (busy timeout 5 s, then `database is locked`); same-connection exclusivity is documented, not lock-enforced. |
| Command locks are never cleaned | `ModeratorCommandService` keeps one `asyncio.Lock` per debate that ever received a command, for the process lifetime. |
| Question feasibility is capacity, not order | Across rounds the check counts free turns, not who will speak when, so it is exact only in the final round; the `round_ending` race (a question arriving while `decide` closes the round) has no dedicated test. |
| Historical questions | The migration 17 backfill may give two historical questions to one party the same answering turn. |
| Topic change during a turn | It applies from the next turn: the turn in progress keeps the old topic. |
| Incomplete calls are estimates | Cancelled or crashed calls record prompt + received output (or the worst case after a crash); the provider's real bill may differ. |
| Truncation is at word level | A truncated intervention may end mid-sentence. |
| `seq` gaps | After a restart `seq` jumps to the next 256 block. |
| Reconnect gives up | After 8 failed attempts (about 46 s) the moderator must press **Reintentar**. |
| No OCR | Scanned PDF pages (no text layer) are rejected as `scanned`. |
| Qdrant local mode | The store is locked by one process: run a single backend process per data dir. |
| Old collections stay | After a model change, the previous `agora_chunks__<space>` collection is left on disk. |
| Hashing embedder | Lexical bag of words for tests/dev; useless as real semantic search. |
| Model-specific threshold | `AGORA_RETRIEVAL_MIN_SCORE` must be recalibrated for any other model. |
| Bounded feedback | At most 8 items and 2400 characters per prompt: with many open contradictions, lower-priority ones (other parties', insufficient evidence) are left out of that turn. |
| Metadata relies on compliance | A contradiction is resolved only if the speaker ends with a valid metadata block; a real model may omit it or malform it (then nothing is resolved). The visible correction wording is not machine-checked. |
| Block cut by `max_tokens` | A generation truncated by the provider inside the block loses it: no correction. |
| Reading past the word limit costs | With correctable own claims the stream is read to its end, so the turn may bill output up to `max_tokens` (plus the block allowance) beyond the visible limit. |
| Sentinel variants | A lookalike variant without `{` or a fence after it stays visible text by design; whitespace around a removed reference is normalized minimally (`Dos (,) refs.` may remain). |
| Repeated rectification | A correction whose resolution does not move writes a row and `correction.recorded` but no `claim.resolved`. |
| Ref collisions | Refs are 6 hex chars; a colliding later claim gets a longer ref, so refs differ in length within a debate. |
| Flags follow the current corpus | On a cache hit, temporal flags are recomputed against today's documents, so a reused verdict may carry flags the original did not. |
| Version grouping | Only by exact normalized `source_title` plus party: differently titled versions of one source are not linked. |
| `publicado: desconocida` | Speaker headers keep the verifier's wording for unknown dates and versions (one shared formatter), rather than omitting the field. |
| Fake verifier | The deterministic `FakeLLM` fact-checker never returns `contradicted`; that path is covered with scripted responses. |
| Cache gaps | Claims whose passages lack a known document hash or embedding space are never cached (each run calls the verifier). |
| User-supplied dates | Dates and versions are never inferred: undated documents stay undated until edited. |
| Exact quotes | An extracted claim whose quote does not match the intervention verbatim is dropped. |
| Retrieval-bound quality | The verifier sees only passages above `AGORA_RETRIEVAL_MIN_SCORE` and within the per-claim top-k/character limits; missing passages give `insufficient_evidence`. |
| Catalog is static | Profiles and their numbers live in code; the Gemini headrooms are estimates from one debate's ledger. |
| Bigger reservations | Reasoning headrooms raise the worst-case estimate of every call, so a small debate budget pauses with `budget_exhausted` sooner with a Gemini model. |
| Truncation heuristic | Without a provider reason, "cut" is guessed from unbalanced brackets over the whole reply, so a reply quoting brackets can be misjudged; litellm reports unknown reasons as `stop`, so this path rarely runs there. |
| Retry inside the timeout | A truncation retry shares the attempt's `AGORA_FACT_CHECK_TIMEOUT_SECONDS`; a slow provider may end the round as `timeout` instead. |
| Previous turn in the query | The retrieval query still includes the previous speaker's turn, so the global block leans towards that speaker's party; the reserved share only guarantees a floor for the current one. |
| Own char share skips | An own passage that would exceed the own share of the character budget is skipped (never truncated) after the first one, even if the whole budget had room. |
| Party attribution | Relies on the explicit `party_id` given at upload; unattributed documents never prove a party position. |
| Sequence gaps on failed openers | A parallel opener whose call fails leaves a gap in the intervention sequences (it opens later with a new one). |
| Retrieval logs on batch fallback | When a parallel batch falls back to the sequential path, the other openers' retrieval logs from the shared preparation stay, so they appear twice once those parties really open. |
| Challenge expiry is rare | Pending challenges expire after `AGORA_CHALLENGE_EXPIRY_ROUNDS` started rounds; in short debates most leftovers expire only when the debate finishes. |
| English reason codes | Diagnostics show machine reasons (`llm_skipped:call_cap`, `repeated_answered`, repetition reasons such as `exact repeat of its intervention #3`) in English; the panel's labels are Spanish. |
| Low retrieval-cache hit rate | Each turn's query includes the latest intervention, so ordinary turns rarely hit; the gains are one embedding per text across party quotas and filtered/global claim searches. |
| Circular cap is often pre-empted | A circular exchange usually also repeats an answered challenge, which is dropped at once; the round-wide pair cap then matters only for challenges created later in the round. |
| Hybrid coordinator scope | The model is asked only on a balance tie with a value signal, at most `AGORA_COORDINATOR_MAX_CALLS_PER_ROUND` times per round; a resumed round counts its calls from zero. |
| Memory is not evidence | Summaries keep intervention references and epistemic categories, but a real model may still summarize poorly; a rejected version falls back to excerpts and the batch is not retried until more turns accumulate. |

### Phase 6 known limitations

| Limitation | Impact |
|------------|--------|
| Real search provider unvalidated | The Perplexity adapter is covered only by mocked HTTP tests; it has not been run against the live API in this repository. Its result quality for Spanish sources is unmeasured. |
| URL checks are lexical | No code fetches URLs today; any future fetch must resolve the host and re-check every address before connecting (DNS rebinding, redirects). |
| Summary quality unmeasured | Memory summaries and coordinator choices are only exercised with FakeLLM; their quality with a real model needs authorized real-model runs. FakeLLM text varies only with concurrent call order, so tests assert structure. |
| Failed vs cancelled calls | The ledger stores both as `incomplete`; analytics report them together (`failed_vs_cancelled_split` unavailable). |
| No provider-billed cost | Costs are Agora's price table applied to reported or estimated usage (`provider_billed_cost` unavailable); the real bill may differ. |
| Orphan checkpoints after a restart | A checkpoint whose deletion failed is retried on the next debate deletion, but that list lives in memory: a restart leaves the thread unreachable in `checkpoints.db`. |
| Promoted source is only the excerpt | Promotion stores the sanitized excerpt and metadata, never the full page (Agora never downloads it). |
| Failed promotion blocks a retry | A promotion whose ingestion fails leaves a `failed` web document with the same `origin_ref`, so promoting that source again answers `409 already_promoted` until that document is deleted. |

### `.env.example`

Template for local settings (`cp .env.example .env`). It holds no
credentials. `.env` and `.env.*` are git-ignored; `.env.example` is
tracked through the `!.env.example` exception.
It does not list the Phase 2 knowledge settings yet; the README gives
the lines to append
(the defaults apply without them). Since Phase 4.1 it lists
`AGORA_MAX_BUDGET_EUR=100` (`Decimal` > 0, the cap for `set_budget`).
The Phase 5 settings are not in it yet (the file is user-owned); the
lines to append are in `odd/tasks/phase-5-advanced-debate-dynamics.md`
(«Manual `.env.example` additions»), and the defaults apply without
them. The Phase 6 web search lines, and the obsolete
`AGORA_PERSONA_CATALOG` and `AGORA_WEB_SEARCH_ENABLED`, are listed in
`odd/tasks/phase-6-env-example-additions.md`.

## Deferred on purpose

| Item | Phase |
|------|-------|
| OCR for scanned PDFs | Later |
| Semantic checking of the visible correction wording | Later |

## Reference repositories

`references/` holds third-party repositories used for inspiration only.
It is git-ignored and never modified.

| Repository | License | Use |
|------------|---------|-----|
| AI-Debate | MIT (LICENSE file) | Ideas only. |
| Agent-Debate | MIT (LICENSE file) | Ideas only. |
| revolution | MIT declared in `pyproject.toml`, no LICENSE file | Ideas only; no code copied. |
| ai-parliament | No license | Ideas only; no code copied. |
