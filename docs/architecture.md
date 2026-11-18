# Agora architecture (Phase 3)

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
                              -> fact_check -> next round | finish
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
| `agora.debate` | `Debate`, `DebateConfig`, `Intervention`, `Round`; repository port; errors | Domain + port |
| `agora.personas` | `Party` (with `color`), `Spokesperson`, `Participant`; the single real catalog + idempotent seeding | Domain |
| `agora.billing` | `TokenUsage`, `CostRecord`, pricing port, `BudgetGuard`, `MeteredLLMClient`, LiteLLM price adapter | Domain + application |
| `agora.llm` | `LLMClient` port, `FakeLLM`, LiteLLM adapter, composition factory | Port + adapters |
| `agora.orchestration.coordinator` | Pure, LLM-free turn coordinator and `@ACRONYM` mention parsing | Application |
| `agora.orchestration` | LangGraph graph, Spanish prompts, `EventBus`, `DebateRunner`, checkpointer | Application |
| `agora.persistence.sqlite` | Connection, migrations, debate/persona/round/cost repositories | Adapter |
| `agora.api` | FastAPI factory + lifespan, REST routes, WebSocket route, schemas | Inbound adapter |
| `agora.knowledge` | Documents, chunks, extraction, chunking, embedders, Qdrant index, ingestion/retrieval services, source policy, `KnowledgeRuntime` | Domain + application + adapters |
| `agora.verification` | Claims, verdicts, round verifications; repository and document-lookup ports; `FactChecker` service, Spanish prompts, JSON schemas, `round_report` serializer | Domain + port + application |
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
| Refusal effect | Debate becomes `paused` with the reason and a Spanish message. |

The fact-checker uses the same metered client as the speakers, so its
calls count towards the debate budget and appear in the ledger:

| Field | Value |
|-------|-------|
| `agent_id` | `fact_checker` |
| `purpose` | `claim_extraction` (one batched call per round) or `fact_check` (one batched call per round, only when some claim needs it) |
| `round_number` | The verified round |
| Model | `AGORA_FACT_CHECK_MODEL`, else `AGORA_DEFAULT_MODEL` |
| Temperature | `0.0` |

The pre-call guard applies before each verification call: a refusal
records the round verification `paused` and pauses the debate.

The LiteLLM adapter forces the local price map
(`LITELLM_LOCAL_MODEL_COST_MAP=True`, no network at import), silences
litellm logging, maps timeouts/auth/rate-limit/API errors to
`agora.llm.errors` with safe messages, and never logs credentials.
Word limits become `max_tokens` via `AGORA_WORDS_TO_TOKENS_FACTOR`, times
`AGORA_MAX_TOKENS_HEADROOM_FACTOR` (see [Word limit](#word-limit)).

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

### Word limit

| Layer | Behaviour |
|-------|-----------|
| Prevention | The prompt states the limit; `max_tokens` gets `AGORA_MAX_TOKENS_HEADROOM_FACTOR` (1.25) so the provider does not cut mid-word. |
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
| `moderator_priority` | The moderator's target (hook for Phase 5). |
| `pending_reply` | The oldest party addressed with `@ACRONYM` that still owes a reply. |
| `opening` | Round 1: every participant once, in configured order. |
| `balance` | Fewest turns this round, then least recently spoken, then order. |

Guards on every rule: a per-agent cap of
`ceil(max_interventions_per_round / participants) + 1` turns per round,
and no consecutive turns while an alternative exists.

A round ends with one of these reasons:

| Reason | When |
|--------|------|
| `max_interventions` | The round reached `max_interventions_per_round`. |
| `all_spoke` | Everyone spoke and no reply is pending. |
| `no_eligible_speaker` | Every participant hit the cap. |
| `no_rule_matched` | Defensive fallback. |

Every turn adds one intervention, so each round ends within
`max_interventions_per_round` decisions and the debate after `rounds`
rounds.

## Orchestration

| Piece | Responsibility |
|-------|----------------|
| Graph | `initialize -> select_speaker -> speak` or `end_round -> fact_check -> select_speaker` (or `finish`); JSON-only state, thread id = debate id, explicit `recursion_limit` = `rounds * (2 * max_interventions_per_round + 5) + 10`. |
| `DebateContext` | Runtime dependencies (repositories, metered client, event sink) closed over by nodes, plus the live intervention mirror. |
| `DebateRunner` | One task and one SQLite connection per running debate; start/stop/shutdown; maps outcomes to statuses. |
| `RoundFactCheckStage` | Built by the runner on the debate connection; verifies each finished round (the last one included) and publishes `round.verified` after persisting. |
| `EventBus` | Assigns a per-debate monotonic, durable `seq` (see below); emission is atomic; bounded queue (1000) per subscriber; an overflowing subscriber is dropped. |

**Why one SQLite connection per debate run.** Repositories commit per
statement and roll back on errors. A connection shared by concurrent
debates could commit or roll back another debate's half-done work. A
private connection per run avoids that; SQLite in WAL mode serializes
writes across connections. API request handlers share one connection and
serialize the only write (debate creation) with a lock.

| Outcome | Status | Reason |
|---------|--------|--------|
| Graph completes | `finished` | — |
| Moderator stop | `stopped` | `moderator_stop` |
| Server shutdown | `stopped` | `server_shutdown` |
| Crash (found at next startup) | `interrupted` | `server_crash` or `server_crash:checkpoint_mismatch` |
| Budget refusal | `paused` | `budget_exhausted` or `pricing_unavailable` |
| LLM error | `failed` | `llm_timeout`, `llm_authentication`, `llm_rate_limit`, ... |
| Unexpected error | `failed` | `internal_error` |

On stop, the live intervention is announced as `intervention.cancelled`,
its partial text is discarded and the open round is closed `cancelled`.

The `fact_check` node runs after `end_round`, so `round.verified` comes
before the next `round.started` and before the final `debate.status`.
Its outcome is stored per round:

| Round verification | When | Debate |
|--------------------|------|--------|
| `completed` | Claims extracted and assessed (possibly none) | Continues |
| `failed` | Invalid JSON or schema, LLM error (`invalid_output: …`, `llm_error: …`), source policy refusal (`external_source_disabled`), unexpected error (`internal_error`), crash (`interrupted`) | Continues; no feedback from that round |
| `paused` | Budget refusal (`budget`) | `paused` (existing runner path) |
| `cancelled` | Stop or shutdown during the verification | `stopped` |
| `not_applicable` | Simulation mode or `fact_check_enabled = false`; no LLM call, `model` and `cost_eur` are `null` | Continues |

- **Idempotent**: a round already `completed`, `failed`, `cancelled` or
  `not_applicable` is neither re-verified nor re-announced.
- **Never invented**: a failed round has no verdicts and is never shown
  as verified.
- `cost_eur` is the sum of the round's `fact_checker` ledger rows.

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

### Startup recovery

Before serving, the app lifespan runs `reconcile_interrupted_debates`.
For each debate still `running` (left so by `kill -9`, power loss, …),
in its own transaction:

1. Open rounds -> `cancelled`.
2. `pending` ledger rows -> `incomplete` (keeping the worst case).
3. `pending` round verifications -> `failed`, error `interrupted`
   (never resumed, so never duplicated).
4. Status -> `interrupted`, reason `server_crash`.
5. The checkpoint's `next_sequence` is compared with the persisted
   interventions; a mismatch is logged (ids and numbers only) and the
   reason becomes `server_crash:checkpoint_mismatch`.
6. A `debate.status` event with the message 'El debate se interrumpió por
   un cierre inesperado del servidor.' is published.

Recovery is idempotent (only `running` rows change) and never resumes
generation: `start` on an interrupted debate answers `not_startable`.

### Migrations

| # | Change |
|---|--------|
| 3 | `cost_records.call_id` (legacy `legacy-<id>`, unique index) and `accounting_status` |
| 4 | `interventions.truncated` (default 0) |
| 5 | `debate_event_sequences` table and `interventions.event_seq` (nullable) |
| 6 | `documents`, `intervention_citations`, `retrieval_logs` tables; `interventions.evidence_status` and `invalid_citation_markers` |
| 7 | `parties.color` (nullable: legacy rows fall back to `#6B7280`) and `parties.catalog_order` (default 0) |
| 8 | `round_verifications` (one row per debate round), `claims` (with nullable verdict columns), `claim_evidence` (passages per verdict; `document_id` is not a foreign key, like citations), `verification_cache` |

The `interrupted` status needs no migration (status is TEXT).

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

### Source policy

`LocalSourcePolicy` is enforced where adapters are wired: the factories in
`agora.knowledge.policy` refuse any embedder or index that is not a local
adapter (`ExternalSourceDisabledError`), `require_source` accepts only
`'local'`, and settings reject `web_search_enabled=true`. There is no
fallback to an external provider.

### Retrieval

`RetrievalService` is independent of the LLM: query -> filters
(`party_ids`, `document_ids`, `source_types`) -> `top_k` -> min score ->
dedupe -> character budget (passages are skipped, never truncated). No
match gives an explicit empty `RetrievalResult`. Every party's documents
are searchable by every speaker, so speakers can cite opponents.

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

## Grounded debates

`grounding_mode` is part of `DebateConfig`: `simulation` (default,
byte-identical Phase 1 prompts) or `documentary` (needs at least one
indexed document at creation).

In documentary mode the speak node does, per turn:

1. **Query**: the question plus the latest intervention, ≤ 1000 chars.
2. **Retrieve** through the runtime's `RetrievalService`. Any error
   (model missing, Qdrant locked) degrades to "no evidence" with a
   warning; the debate continues.
3. **Log** one `retrieval_logs` row: query sha256 and length, result
   count, top score, chunk ids, latency. No query or passage text.
4. **Prompt**: passages numbered `[F1]..[Fn]` in rank order inside a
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
| `null` | Simulation mode |

### Political accuracy

Both modes tell the model it is a **simulated** spokesperson, never a
real politician or an official representative, and forbid inventing
party positions.

| Mode | Prompt rules |
|------|--------------|
| `simulation` | No documented positions exist: every policy stance is a `[hipotético]` argument, never asserted as the party's official position. |
| `documentary` | Passages show their party (or «sin partido»). A party's position may be stated only with a citation to a passage of *that* party; other parties' passages may be cited as theirs. When no passage of the speaker's party was retrieved, the turn adds «No consta documentación de <partido> sobre este punto». Absence of evidence ≠ having no position; `[hipotético]` arguments stay apart from documented positions. |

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
   `chunk_id@content_hash@embedding_space`. Hits are reused (markers
   remapped by chunk) and flagged `from_cache`. When a passage's document
   hash or embedding space is unknown, the claim is never cached.
6. **Verify**: one batched `fact_check` call for the remaining claims
   (identical claims share one entry); passages are numbered `E1..En` per
   claim. Outcomes are written to the cache.
7. **Post-validate** deterministically (also on cache hits):

| Rule | Effect |
|------|--------|
| Unknown or repeated `E` markers | Dropped; evidence is never fabricated |
| `supported` without a `supports` passage, `contradicted` without a `contradicts` one | `insufficient_evidence`, high uncertainty |
| Both supporting and contradicting evidence | `insufficient_evidence`, high uncertainty; never resolved for either side |
| Party position: passage of another party | Downgraded to `context`, so it cannot prove or refute the position |
| Non-verifiable kind | Always `not_verifiable`, no evidence |

A claim the verifier leaves out keeps no verdict («Sin resultado» in the
UI); when none of the requested verdicts comes back, the round fails.
The result is persisted atomically per round (`save_round`).

### Attribution and injection rules

| Rule | Behaviour |
|------|-----------|
| Neutrality | The prompts never rank or compare parties, endorse positions or declare winners. |
| Party documents | A party's position is supported or contradicted only by documents uploaded with that `party_id`; a program not mentioning a proposal is not opposition to it. |
| Programs | A program proves a party proposes something, not that the measure works. |
| Dates and nuance | The verifier is told to weigh dates, scope and conditions, and to raise uncertainty for old or conflicting passages. |
| Untrusted data | Interventions, claims and passages sit inside `<intervenciones>`, `<afirmacion>` and `<documentos>` blocks marked as untrusted; `<`/`>` become guillemets and `[F..]`/`[E..]` become `(F..)`/`(E..)`, so no text can close a block or forge a marker. |
| Local only | `web_search_enabled` makes the fact-checker refuse (`ExternalSourceDisabledError`); only a local `RetrievalService` is accepted. |

Bump `PROMPT_VERSION` (now `fact-check-v1`) whenever a fact-check prompt
changes, so old verdicts are never reused.

`FakeLLM` answers both purposes deterministically
(`agora/llm/fake_fact_check.py`): at most two claims per intervention (a
sentence with a digit is `factual`, proposal phrasing is an own-party
`party_position`); a claim is `supported` when one passage holds at least
60 % of its long words (for party positions, only target-party passages),
otherwise `insufficient_evidence`. It never answers `contradicted`.

### Feedback to participants

From round 2 on, documentary prompts receive the **previous round's**
findings, only when that verification is `completed`:

1. The speaker's own `contradicted`, then `insufficient_evidence` claims.
2. Other participants' `contradicted` claims.
3. At most 6 items; quotes ≤ 200 and explanations ≤ 240 characters,
   single-line and neutralized.

The section «Verificación independiente de la ronda N» comes with rules:
rectify own contradicted claims, never present contradicted claims as
facts, insufficient evidence neither confirms nor refutes. Without
findings the prompts are unchanged. Past interventions are never edited.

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
| `GET` | `/api/debates/defaults` | Default `DebateConfig` plus `grounding_modes` |
| `POST` | `/api/debates` | `{question, party_ids, config?}` -> `201` debate; `422` with `detail` for <2, duplicate or unknown parties, invalid limits, web search enabled, or documentary mode without an indexed document |
| `GET` | `/api/documents` | Document rows (SQLite only; never loads the model) |
| `POST` | `/api/documents` | Multipart `file`, `party_id?`, `source_type?` -> `201` created/updated, `200` unchanged/failed, `409` duplicate (`duplicate_of`), `413`, `415`, `422` unknown party, `503` knowledge unavailable |
| `POST` | `/api/documents/{id}/reindex` | `200`; `404` unknown; `410` managed copy missing |
| `DELETE` | `/api/documents/{id}` | `204`; `404` unknown |
| `GET` | `/api/documents/{id}/chunks/{chunk_id}` | The stored passage (file, page, section, text); `404` if not in the active index |
| `GET` | `/api/debates/{id}` | `{debate, participants, rounds, interventions, costs, verifications}`; `404` if unknown |

`config.fact_check_enabled` (default `true`) is accepted on creation and
returned by the defaults; it only takes effect in documentary mode.
`verifications` lists one entry per round verification (empty for older
debates or before the first round ends), with the same shape as the
`round.verified` payload: `round_number`, `status`, `model`, `error`,
`claim_count`, `cost_eur` (decimal string or `null`), `started_at`,
`completed_at` and `findings` (claim, kind, quote, normalized text,
verdict, explanation, uncertainty, `from_cache`, evidence passages). One
serializer (`verification/report.round_report`) builds both, so live and
stored views never diverge.

## WebSocket protocol (`/ws/debates/{id}`)

Every server message: `{type, debate_id, intervention_id, seq, payload}`.
Client messages: `{"type":"start"}` and `{"type":"stop"}`.

| Type | Payload | Notes |
|------|---------|-------|
| `debate.snapshot` | GET detail + `live_intervention` (`null` or started fields + `text`) | Sent once on connect; its `seq` is the cursor. |
| `debate.status` | `status`, `reason`, `message` | `message` is Spanish or `null`. |
| `round.started` | `round_number` | |
| `round.completed` | `round_number`, `status`, `reason` | `completed` or `cancelled`. |
| `round.verified` | Same as a REST `verifications` entry | After the round's verification is persisted; also for `paused`, `cancelled` and `not_applicable`. Before the next `round.started`. |
| `intervention.started` | `intervention_id`, `party_id`, `acronym`, `display_name`, `round_number`, `sequence`, `kind`, `reason`, `addressed_by` | |
| `intervention.token` | `text` | Append to that intervention id only. |
| `intervention.completed` | `intervention` | Same shape as REST interventions (incl. `truncated`, `evidence_status`, `citations`, `invalid_citation_markers`) except `event_seq`, which is the envelope `seq`. |
| `intervention.cancelled` | `reason` | Discard the partial text. |
| `cost.updated` | `total_eur`, `by_agent`, `remaining_eur`, `max_cost_eur`, `actual_eur`, `estimated_eur`, `has_incomplete` | Decimal strings; see the call ledger. |
| `error` | `code`, `message` | `seq: null` when replying to a client message. |

| Rule | Behaviour |
|------|-----------|
| Ordering | Live events have `seq` > snapshot cursor; clients ignore `seq <= cursor`. After a restart the new snapshot cursor is above every earlier `seq`. |
| Unknown debate | `error` then close `4404`. |
| Slow client | Close `1013`; the client reconnects for a fresh snapshot. |
| Reconnect | Always yields a fresh snapshot; the client adopts its `seq` as cursor. |
| Disconnect | Only unsubscribes; the debate keeps running. |

## Settings

All settings are environment variables (or `.env`, never committed).

| Variable | Default | Meaning |
|----------|---------|---------|
| `AGORA_DATA_DIR` | `data` | Holds `agora.db` (app) and `checkpoints.db` (LangGraph). |
| `AGORA_LOG_LEVEL` | `INFO` | Logging level. |
| `AGORA_LLM_BACKEND` | `fake` | `fake` (no keys, no network) or `litellm`. |
| `AGORA_DEFAULT_MODEL` | `fake/debate` | Model when a spokesperson has no override. |
| `AGORA_LLM_TIMEOUT_SECONDS` | `60.0` | Per-call timeout. |
| `AGORA_LLM_TEMPERATURE` | `0.7` | Sampling temperature. |
| `AGORA_FACT_CHECK_MODEL` | unset | Fact-checker model; falls back to `AGORA_DEFAULT_MODEL`. |
| `AGORA_FAKE_STREAM_DELAY_SECONDS` | `0.0` | Delay between fake tokens (makes streaming visible). |
| `AGORA_USD_TO_EUR_RATE` | `0.92` | Manually maintained conversion rate. |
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
| `AGORA_WEB_SEARCH_ENABLED` | `false` | `true` is rejected at startup. |

Derived paths under `AGORA_DATA_DIR`: `models/` (model cache),
`qdrant/` (vector store), `documents/` (read-only managed copies).

Provider keys for `litellm` (e.g. `OPENAI_API_KEY`) are read by litellm
from the environment.

Debate limits (`DebateConfig`, per debate): `rounds` 3,
`max_interventions_per_round` 10, `max_words_per_intervention` 300
(20–2000), `max_cost_eur` 1.0, `grounding_mode` `simulation`,
`fact_check_enabled` `true` (documentary only).

## Factual integrity

| Rule | Behaviour |
|------|-----------|
| Participants | Real parties with simulated spokespeople named after the party; never a real politician. Historical debates may show legacy fictional parties (`is_fictional`). |
| Positions | Never invented: only documents associated with the party back its position (see [Political accuracy](#political-accuracy)). |
| Simulation | `grounding_mode = simulation`: no documents, no citations, stances labelled `[hipotético]`; the UI shows "Modo simulación" and labels every statement "Declaración simulada". |
| Documentary | Only passages retrieved for that turn may be cited; claims without them are marked `[sin verificar]`; the UI shows the evidence status instead of "Declaración simulada". |
| Citation validation | Per intervention (`evidence_status`): a valid `[Fn]` marker proves the passage was retrieved for that turn, not that the claim is true. |
| Factual verification | Per round (Phase 3): extracted claims are assessed against the corpus by the independent fact-checker (see [Fact-checking](#fact-checking)). Party programs prove declared positions, not effects. Simulation rounds are `not_applicable`, never "verified". |
| Web search | Disabled; the API and settings reject `web_search_enabled: true`. |

## Frontend

Vite + React + strict TypeScript, Spanish UI copy, container/presentational
split. No state library: a pure reducer plus a WebSocket hook.

| Path | Role |
|------|------|
| `src/api/` | DTO types, REST client (`ApiError` with Spanish messages), `formatEur` |
| `src/debate/protocol.ts` | WebSocket events as a discriminated union |
| `src/debate/debateReducer.ts` | Pure: snapshot reset, `seq` cursor, live text keyed by intervention id, error clearing |
| `src/debate/useDebateSocket.ts` | One live socket, dispatches events, `start()`/`stop()`/`retry()`, bounded reconnect |
| `src/debate/alerts.ts` | Pure classification of connection, blocking and noncritical alerts |
| `src/debate/views.ts` | Pure: resolves verification parties (claim, target, evidence) to name, handle and color |
| `src/components/` | `SimulationNotice`, `PartySelector`, `DebateSetupForm` (mode radios, fact-check toggle), `DebateStatusBar`, `InterventionList`, `InterventionCard` (citation-validation badge, `[sin verificar]` marks), `CitationList` (on-demand passages), `RoundVerificationPanel`, `DocumentUploadForm`, `DocumentList`, `StopButton` |
| `src/containers/` | `DebateSetupContainer` (loads parties + defaults, posts), `DebateContainer` (socket; sends `start` once for a `created` debate), `DocumentsContainer` (upload/list/reindex/delete behind the **Documentos** toggle) |

### Verification panel

| Piece | Behaviour |
|-------|-----------|
| State | `round.verified` is part of the event union; the reducer loads `verifications` from the snapshot (`?? []` for older payloads), upserts by `round_number` and keeps them sorted; replays are dropped by the `seq` cursor. |
| Panel | «Verificación independiente · Ronda N» after the round's interventions: round status, the note that a valid citation does not mean a supported claim, then one finding per claim (kind, quote, normalized text when different, verdict, uncertainty, explanation). |
| Evidence | Opens on demand with a button (`aria-expanded`/`aria-controls`); each passage shows its file, party and relation. |
| Anchors | Findings link to `#intervention-<id>`; intervention cards carry that id. |
| Neutral | No per-party scores, counts or rankings. Verdict colors are fixed status colors (never party colors) with text and border style. |
| Statuses | Failure codes map to Spanish reasons (unknown ones read `Motivo: …`); `not_applicable` reads «No aplica en modo simulación» or «verificación desactivada». |
| Labels | The intervention badge reads «Validación de citas: …», kept apart from the verdicts. |
| Setup | «Verificación de hechos» checkbox only in documentary mode, defaulting to `fact_check_enabled`; sent only for documentary debates. |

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
| No retry | Unmount or new debate, close `4404`, or a terminal status (`finished`, `stopped`, `failed`, `interrupted`). |
| State | The fresh snapshot replaces the state; events with `seq <= cursor` are dropped, so no intervention or text is duplicated. |
| `start` | Sent once per mount, only when the socket is open and the snapshot says `created`; never re-sent on reconnect. |
| `stop` | Not queued: while disconnected it is reported as not sent (the debate may have ended meanwhile) and cleared by the next snapshot. |

### Errors shown to the moderator

| Kind | Examples | Lifecycle |
|------|----------|-----------|
| Connection | Reconnecting, lost, stop not sent | Not dismissable; disappears once a snapshot arrives. |
| Blocking | `debate_not_found` | Not dismissable. |
| Noncritical | `not_running`, `already_running`, `invalid_message`, `not_startable` | **Cerrar**; also cleared by the next status change or snapshot. |
| Terminal state | `paused`, `stopped`, `failed`, `interrupted` | Not an alert: the status bar always explains it, from the message, the reason or a default text. |

Costs show the confirmed amount first and the estimated part labelled
(`0,0123 € (estimado: 0,0040 €) / 1 €`), plus 'Incluye llamadas
interrumpidas con coste estimado' when `has_incomplete`. Truncated
interventions read 'Intervención recortada al límite de palabras'.

## Known limitations

| Limitation | Impact |
|------------|--------|
| No resume | `paused` and `interrupted` debates cannot continue; budget extension is a later phase. |
| Incomplete calls are estimates | Cancelled or crashed calls record prompt + received output (or the worst case after a crash); the provider's real bill may differ. |
| Truncation is at word level | A truncated intervention may end mid-sentence. |
| `seq` gaps | After a restart `seq` jumps to the next 256 block. |
| Reconnect gives up | After 8 failed attempts (about 46 s) the moderator must press **Reintentar**. |
| No OCR | Scanned PDF pages (no text layer) are rejected as `scanned`. |
| Qdrant local mode | The store is locked by one process: run a single backend process per data dir. |
| Old collections stay | After a model change, the previous `agora_chunks__<space>` collection is left on disk. |
| Hashing embedder | Lexical bag of words for tests/dev; useless as real semantic search. |
| Model-specific threshold | `AGORA_RETRIEVAL_MIN_SCORE` must be recalibrated for any other model. |
| Feedback horizon | Participants only see findings of the immediately previous round. |
| Fake verifier | The deterministic `FakeLLM` fact-checker never returns `contradicted`; that path is covered with scripted responses. |
| Cache gaps | Claims whose passages lack a known document hash or embedding space are never cached (each run calls the verifier). |
| No document dates or versions | Documents only carry ingested/updated times and `content_hash`; outdated passages are caught only if the model reads dates inside them. |
| Exact quotes | An extracted claim whose quote does not match the intervention verbatim is dropped. |
| Retrieval-bound quality | The verifier sees only passages above `AGORA_RETRIEVAL_MIN_SCORE` and within the per-claim top-k/character limits; missing passages give `insufficient_evidence`. |
| Party attribution | Relies on the explicit `party_id` given at upload; unattributed documents never prove a party position. |

### `.env.example`

Template for local settings (`cp .env.example .env`). It holds no
credentials. `.env` and `.env.*` are git-ignored; `.env.example` is
tracked through the `!.env.example` exception.
It does not list the Phase 2 knowledge settings yet; the README gives
the lines to append
(the defaults apply without them).

## Deferred on purpose

| Item | Phase |
|------|-------|
| OCR for scanned PDFs | Later |
| Pause/resume, budget extension, moderator interventions, topic change | Later |
| LLM coordinator fallback | 5 |
| Parallel openings, summaries | Later |
| Debate history browser | Later |
| Web search (wired only when enabled, so a disabled debate has no code path to the web) | Later |

## Reference repositories

`references/` holds third-party repositories used for inspiration only.
It is git-ignored and never modified.

| Repository | License | Use |
|------------|---------|-----|
| AI-Debate | MIT (LICENSE file) | Ideas only. |
| Agent-Debate | MIT (LICENSE file) | Ideas only. |
| revolution | MIT declared in `pyproject.toml`, no LICENSE file | Ideas only; no code copied. |
| ai-parliament | No license | Ideas only; no code copied. |
