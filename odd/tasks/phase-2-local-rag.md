# Phase 2 — Local RAG and document grounding

## Objective

Local document ingestion (PDF/TXT/MD/DOCX), local embeddings, persistent
Qdrant index, LLM-independent semantic retrieval and a document-grounded
debate mode with validated, persisted, displayed citations. Phase 3
(fact-checker) and later phases are out of scope.

## Problem / why

Phase 1 debates are pure simulation: personas speak without evidence and
`Intervention.citations` is always empty. Phase 2 grounds interventions in
the user's local corpus without any external service.

## Scope (authorized: Phase 2 only)

Ingestion, embeddings, Qdrant, retrieval, grounded mode, citations,
source-access enforcement, frontend document management, tests, docs.
Out of scope: OCR, web search, fact-checking (Phase 3), resume of
interrupted debates, history browser.

## Constraints

- Preserve Phase 0/1/1.1 behavior, REST/WS envelope and cost controls;
  schema changes only via new appended migrations (latest is 5).
- Conventions: Python 2-space, single quotes, 80 cols, mypy strict,
  Protocol ports in `<feature>/ports.py`, errors in `<feature>/errors.py`,
  Spanish UI/prompt text, English code/comments/docs.
- No paid LLM calls, no external embedding API, no network in tests
  (tests use a deterministic local hashing embedder + Qdrant local mode
  on tmp paths). Do not modify `references/`.
- Branch `feat/phase-2-local-rag` from `main` (429c28f). Delivery
  strategy `single-pr` (as in previous phases); push/PR/merge are the
  user's decision. RDD globally off → ordinary checks only.

## Design decisions

- **Embedding model**: `intfloat/multilingual-e5-small` (384 dims,
  ~118M params, ~470 MB on disk, ~1 GB RAM on CPU, 512-token max input,
  strong multilingual/Spanish retrieval). E5 requires `query: ` /
  `passage: ` prefixes; the adapter applies them. Configurable via
  `AGORA_EMBEDDING_MODEL`; `AGORA_EMBEDDING_LOCAL_FILES_ONLY` forbids
  hub downloads after the first fetch. Inference always local (CPU torch).
- **Embedding space**: `space_id = slug(model) + '-' + dim`. Qdrant
  collection `agora_chunks__<space_id>`; each document row records the
  space it was embedded in. A model change uses a new collection (vectors
  never mixed) and marks documents `stale` until reindexed.
- **Identity**: `document_id = 'doc-' + sha256(casefold(filename) + '|' +
  (party_id or ''))[:16]` — same filename+party re-upload updates the same
  document. Content hash (sha256 of bytes) decides: same hash + same
  space → no-op (`unchanged`, no re-embedding); same hash under another
  identity → rejected as duplicate (`duplicate_of`); different hash →
  reindex (replace vectors). `chunk_id = f'{document_id}:{index:04d}'`;
  Qdrant point id = uuid5(NAMESPACE, space_id + chunk_id).
- **Storage**: uploads copied read-only into `data/documents/<document_id>/
  <sha256><ext>`; originals never touched. Reindex reads the managed copy.
- **Extraction**: pypdf per page (page numbers kept), python-docx with
  heading-based sections, Markdown heading sections, TXT plain. Errors:
  empty, corrupted, unsupported, scanned (PDF pages with no text layer;
  no OCR). Failures are persisted (`status='failed'`, `error_code`).
- **Chunking**: ~1000 chars, 150 overlap, within one segment (never
  crosses pages/sections), whitespace-boundary aware, deterministic.
- **Consistency**: SQLite row is the source of truth; index write order is
  delete old points → upsert new points → commit row `indexed`. Removal:
  delete points → delete row → delete managed copy. A failure leaves the
  row `failed` and no orphan points of the new version.
- **Retrieval**: `RetrievalService(embedder, index)` — query → filters
  (party_ids, document_ids, source_types) → top_k (default 6) → min score
  (0.82 default, calibrated for e5-small in T8a; model-specific) → total
  char budget (default 4000). Explicit
  `RetrievalResult(passages=(), empty=True)` for no results. All parties'
  documents are searchable by every agent.
- **Source policy**: `web_search_enabled` stays False; the service layer
  builds only local adapters (`LocalSourcePolicy`) and refuses any
  non-local retriever/embedder; the API keeps rejecting
  `web_search_enabled=True`. No fallback to external providers.
- **Grounded mode**: `GroundingMode = Literal['simulation','documentary']`.
  In documentary mode the speak node retrieves passages before speaking,
  renders them as a numbered `[F1]..[Fn]` evidence block marked as
  untrusted data (delimiters escaped inside passage text), and instructs:
  cite with `[Fn]`, separate evidence from own reasoning, mark
  unsupported claims `[sin verificar]`, absence of evidence ≠ falsity,
  party programs show declared positions, not proven effects, no
  independent fact-check performed. After streaming, markers are parsed
  and validated against the passages actually retrieved for that turn;
  only valid ones become `Citation`s (document_id, chunk_id, filename,
  page, section, short excerpt). Invalid/fabricated markers are recorded
  as `invalid_citation_markers`. `evidence_status`: `supported` |
  `unsupported` (no valid citation) | `no_evidence` (nothing retrieved).
  Streamed text == persisted text (Phase 1.1 invariant kept).
- **Diagnostics**: `retrieval_logs` table (debate, round, agent, query
  sha256 + length, result count, top score, chunk ids, latency) — no
  query or passage text stored.

## Tasks

- [x] **T1 Knowledge domain + extraction + chunking** — models, ports,
  errors, PDF/TXT/MD/DOCX extractors, chunker, fixtures. Route: delegated
  (writer trigger: several non-trivial new files).
- [x] **T2 SQLite: documents, citations, mode, diagnostics** — migration 6,
  document repository, retrieval log repository. Route: delegated.
- [x] **T3 Embeddings + Qdrant index** — sentence-transformers adapter,
  hashing test embedder, embedding space, Qdrant local index with
  filters. Route: delegated.
- [x] **T4 Ingestion + retrieval services + source policy** — dedupe,
  reindex, removal, stale detection, retrieval budget, local-only
  enforcement. Route: delegated.
- [x] **T5 API: document routes, config, wiring** — upload/list/reindex/
  delete/passages endpoints, settings, lifespan wiring. Route: delegated.
- [x] **T6 Grounded debate orchestration** — mode, prompts, retrieval in
  speak node, citation parsing/validation, persistence, events, FakeLLM
  grounded responder, diagnostics. Route: delegated.
- [x] **T7 Frontend** — document management, mode selector, citation
  display, evidence-unavailable states. Route: delegated.
- [x] **T8 Docs + end-to-end** — README/architecture/model docs, full
  grounded FakeLLM debate e2e, restart persistence. Route: delegated.
  - [x] T8a threshold recalibration for e5 (0.3 -> 0.82)
  - [x] T8b scenario coverage, e2e, offline guard
  - [x] T8c docs

## Acceptance criteria

Definition of done items 1–11 of the Phase 2 brief; all existing tests
(251 pytest, 80 vitest) plus new ones pass; ruff, mypy, tsc, oxlint
clean; required scenario tests present (contradictory docs, insufficient
info, no results, conflicting parties, duplicates, modified docs, no page
metadata, fabricated citations, embedded malicious instructions,
empty/corrupted files, restart persistence).

## Checks

`poetry run pytest -q`, `poetry run ruff check .`, `poetry run ruff
format --check .`, `poetry run mypy`, `cd frontend && npx vitest run &&
npx tsc -b && npx oxlint`.

## Progress

- Baseline on main 429c28f: 251 pytest, 80 vitest pass; `.env.example`
  present. Dependencies added (uncommitted until T1).
- T1 done (commit `feat(knowledge): add document extraction and chunking`;
  hash recorded in the T2 entry since a commit cannot contain its own
  hash). Checks: pytest 291 passed, ruff check clean, ruff format clean,
  mypy clean (126 files). Port `DocumentRepository.list_documents` and
  `find_by_hash -> list[Document]` (hash is not unique across identities).
- T1 commit: cf4c83c.
- T2 done (commit `feat(persistence): add document and retrieval log
  storage`): migration 6 (documents, intervention_citations,
  interventions.evidence_status/invalid_citation_markers, retrieval_logs),
  `SqliteDocumentRepository`, `SqliteRetrievalLogRepository`,
  `RetrievalLogEntry` model + port. Grounding mode lives in the debates
  `config` JSON (no column). Intervention citation read/write deferred to
  T6. Checks: pytest 304 passed, ruff check clean, ruff format clean, mypy
  clean (130 files).
- T2 commit: a98993d.
- T3 done (commit `feat(knowledge): add local embeddings and qdrant
  index`): knowledge settings (embedding backend/model/device/batch,
  chunking, retrieval budget, upload limit, `models_dir`, `qdrant_path`,
  `documents_dir`), `SentenceTransformerEmbedder` (lazy, thread-safe, E5
  prefixes, injectable model factory), `HashingEmbedder` (accent-folded
  bag of words with Spanish stopwords), `embedding_space_id`,
  `build_embedder`, `QdrantVectorIndex` + `open_qdrant_client`. Payload
  indexes are not created: Qdrant local mode ignores them and warns.
  Real-model test skipped unless `AGORA_RUN_MODEL_TESTS=1`. Checks: pytest
  326 passed / 1 skipped, ruff check clean, ruff format clean, mypy clean
  (137 files).
- T3 commit: 91dd485.
- T4 done (commit `feat(knowledge): add ingestion and retrieval
  services`): `IngestionService` (ingest/reindex/remove/
  reconcile_embedding_space, asyncio.Lock, read-only managed copies,
  Spanish `ERROR_MESSAGES`), `RetrievalService` (`retrieve`, `search` ->
  `RetrievalReport` with latency/top_score), `LocalSourcePolicy` +
  `build_retrieval_service` / `build_ingestion_service`,
  `ExternalSourceDisabledError`, `ManagedCopyMissingError`, settings
  `web_search_enabled` (True rejected) and budget >= chunk_size check.
  Choices: unsupported extension and oversize uploads are rejected before
  anything is stored (no row: there is no format to record); duplicates
  also consider `stale` rows; a failed new version clears the previous
  points too so the index matches the `failed` row; points of an old
  embedding space stay in its unused collection. Checks: pytest 362
  passed / 1 skipped, ruff check clean, ruff format clean, mypy clean
  (144 files).
- T4 commit: 262557f.
- T5 done (commit `feat(api): add local document management endpoints`):
  `KnowledgeRuntime` (lazy build under an asyncio.Lock, reconciles the
  embedding space on first build, failed builds not cached ->
  `KnowledgeUnavailableError` -> 503, `close()` releases Qdrant;
  `await runtime.retrieval()` for T6), on `app.state.knowledge`.
  Repository choice: the runtime gets a `SqliteDocumentRepository` on the
  shared connection plus the app write lock and runs every mutation under
  it (an upload therefore blocks debate creation while it embeds).
  Routes `/api/documents`: list (SQLite only, never builds the runtime),
  upload (201 created/updated, 200 unchanged/failed, 409 duplicate with
  `duplicate_of`, 413, 415, 422 unknown party/nameless file, 503),
  reindex (200, 404, 410 missing copy), delete (204, 404), chunk passage
  (`VectorIndex.get_chunk`, 404). Filenames reduced to the basename.
  `CitationOut` types `InterventionOut.citations`. API tests use the
  hashing backend. Checks: pytest 377 passed / 1 skipped, ruff check
  clean, ruff format clean, mypy clean (147 files).

- T5 commit: d44ce4c.
- T5b done (commit `fix(api): release write lock while embedding
  documents`): `LockedDocumentRepository` wraps the shared-connection
  document repository and holds the app write lock only around each
  SQLite write (save/delete/mark_stale_except); `KnowledgeRuntime` no
  longer holds it for whole ingest/reindex/remove calls, the ingestion
  service's own lock still serializes them. Test: a debate is created
  (201) while an upload is blocked mid-embedding (RED on the old code:
  the create never returned). Checks: pytest 378 passed / 1 skipped,
  ruff check clean, ruff format clean, mypy clean (147 files).

- T5b commit: 20ee26b.
- T6 part 1 (commit `feat(debate): persist citations and evidence
  status`): `GroundingMode` gains `documentary` (`GROUNDING_MODES`),
  `EvidenceStatus` (supported/unsupported/no_evidence), `Intervention.
  evidence_status` (None in simulation) and `invalid_citation_markers`;
  `citation_excerpt` (word-boundary cut, ≤300 chars). Persistence
  decision: `intervention_citations` is canonical, written in the same
  transaction as the intervention (any failure rolls both back); new rows
  keep `'[]'` in the legacy JSON column; reads fall back to the legacy
  JSON only when the table has no row for that intervention.
  `InterventionOut` exposes `evidence_status` and
  `invalid_citation_markers`. Checks: pytest 385 passed / 1 skipped, ruff
  check clean, ruff format clean, mypy clean (147 files).

- T6 part 1 commit: afa290f.
- T6 part 2 done (commit `feat(orchestration): ground documentary
  debates in local passages`): `orchestration/grounding.py` (bounded
  query = question + latest intervention ≤1000 chars, no party filter,
  `F1..Fn` in rank order, `validate_citations` for `[F1]`, `[F1, F3]`,
  `[F1; F3]`, `[F1][F2]`, dedupe in first-appearance order, unknown
  markers kept verbatim; any retrieval error → no evidence + warning;
  `retrieval_logs` row per successful search, query sha256 only).
  Documentary system/user prompt builders (simulation prompts
  byte-identical); passage text and history get `<`/`>` replaced by
  single guillemets and passage `[F..]` sequences become `(F..)`.
  `DebateRunner(retrieval_provider=...)`, app passes
  `knowledge.retrieval`; `DebateContext.retrieval/retrieval_logs`.
  API: documentary with no `indexed` document → 422
  `config.grounding_mode` 'No hay documentos indexados para el modo
  documental.'; `/api/debates/defaults` adds `grounding_modes`.
  `SpanishDebateResponder` cites the first and last provided markers and
  adds a `[sin verificar]` sentence (none with an empty block). Budget:
  the metered client estimates prompt tokens from the request messages,
  so the evidence is counted. Test-first: T5b RED observed; T6 tests were
  written right after the code (not observed RED). Checks: pytest 424
  passed / 1 skipped, ruff check clean, ruff format clean, mypy clean
  (152 files).

- T6 part 2 commit: cdb7568 (T6 = afa290f + cdb7568; T5b = 20ee26b).
- T7 done in two commits. Part 1 `feat(frontend): add local document
  management` (48755a4): document client (`listDocuments`,
  `uploadDocument` with FormData, `reindexDocument`, `deleteDocument`,
  `getChunk`), `ApiError.duplicateOf` from the 409 object detail,
  `DocumentsContainer` + `DocumentUploadForm` + `DocumentList` behind a
  'Documentos' toggle in the header (the debate flow stays mounted),
  outcome messages per ingest action, duplicate named by filename,
  confirmed deletion, per-row busy states. Part 2 `feat(frontend): show
  citations and evidence status`: `GroundingMode`/`EvidenceStatus`/
  `Citation` types, mode radios from `grounding_modes` with documentary
  helper text, `grounding_mode` always sent, mode-aware notice (moved from
  the app header into the setup form and the debate view), evidence badge
  replaces 'Declaración simulada' in documentary mode, citation list
  (page only when present) with on-demand passage loading (404 → 'El
  fragmento ya no está disponible en el índice.'), `[sin verificar]`
  highlighted with `<mark class="unverified">`, invalid markers note.
  Citations are listed in stored order, never mapped to `[Fn]`.
  Test-first: client and documents-container tests RED before code; part
  2 tests (components, setup, container, reducer/views, app) RED (18
  failing) before code. Checks: vitest 120 passed, tsc clean, oxlint
  clean, vite build ok.

- T7 commits: 48755a4 + a65efd6.
- T8a done (commit `fix(knowledge): calibrate retrieval score threshold
  for e5`): real-model measurements showed relevant Spanish pairs at
  0.84–0.87, wrong passages 0.78–0.80, unrelated ≤0.76, so the 0.3 floor
  filtered nothing. Default `retrieval_min_score` = 0.82 (model-specific,
  documented). Hashing-based tests already set their own floor (API
  conftest 0.05, `open_stack` 0.05). Gated tests extended: the real model
  ranks the relevant passage first and an unrelated query returns an empty
  `RetrievalResult` through ingestion + Qdrant on tmp_path under the
  default floor; `AGORA_TEST_MODELS_DIR` selects the model cache. Gated
  run (local files only, offline): 2 passed (relevant 0.844, wrong
  0.802/0.788, unrelated ≤0.752). Checks: pytest 424 passed / 2 skipped,
  ruff, format, mypy clean.
- T8b done (commit `test: cover phase 2 grounding scenarios end to end`):
  multi-round (2 rounds, 3 parties) documentary debate over REST + WS,
  injected-instructions document traced ingestion -> retrieval -> escaped
  prompt block with only valid citations, suite-wide autouse guard
  (`tests/conftest.py`) refusing non-loopback sockets and real model loads
  unless `AGORA_RUN_MODEL_TESTS=1`, guard tests. Manual smoke with the real
  model + FakeLLM: first upload (model load from cache + 1 chunk) 4.38 s,
  1 chunk 33 ms, 7 chunks 261 ms, retrieval 19–44 ms (avg 25 ms), 6/6
  interventions supported with citations, RSS 1.15 GB -> 1.27 GB. Checks:
  pytest 431 passed / 2 skipped, ruff, format, mypy clean.
- T8c done (commit `docs: document phase 2 local rag`): README (modes,
  documentary run, document management, Phase 2 settings, `.env.example`
  lines for the user to append), architecture (knowledge pipeline,
  consistency/ordering, embedding space + stale, source policy, retrieval
  + threshold calibration, grounded speak node, migration 6, API, model
  resources, limitations). T8a = fdeefee, T8b = 4bb5400.

## Acceptance checklist (Definition of done of the Phase 2 brief)

- [x] 1. PDF, TXT, Markdown and DOCX can be indexed —
  `test_ingests_supported_formats`, `test_upload_each_format_and_list`;
  smoke run with the real model.
- [x] 2. Embeddings generated locally — `SentenceTransformerEmbedder`
  (CPU), gated real-model tests (2 passed offline),
  `test_real_model_is_never_loaded_in_default_runs`,
  `test_non_loopback_connections_are_refused`.
- [x] 3. Qdrant persists the vector index —
  `test_index_persists_after_reopening_the_client`,
  `test_restart_keeps_documents_searchable_without_reembedding`.
- [x] 4. Semantic retrieval returns relevant passages —
  `tests/knowledge/test_retrieval.py`; real e5: relevant 0.844 vs
  unrelated <= 0.752, floor 0.82 (T8a).
- [x] 5. Agents consult documents across parties —
  `test_contradictory_programs_are_cited_across_parties`.
- [x] 6. Grounded interventions include valid citations —
  `test_documentary_debate_cites_resolvable_passages`,
  `test_fabricated_markers_are_recorded_not_cited`.
- [x] 7. Unsupported claims not presented as verified — evidence_status
  unsupported/no_evidence, `[sin verificar]` rule and highlight,
  `test_unrelated_question_has_no_evidence`, no fact-check claim in prompts
  and notices.
- [x] 8. Frontend document management — DocumentsContainer tests (vitest
  120 passed).
- [x] 9. Simulation mode keeps working — `test_simulation_mode_is_unchanged`,
  all Phase 1.1 tests still pass.
- [x] 10. Existing and new tests pass — pytest 431 passed / 2 skipped
  (gated model tests), vitest 120; ruff, format, mypy, tsc, oxlint clean.
- [x] 11. Complete grounded FakeLLM debate succeeds —
  `test_multi_round_documentary_debate_end_to_end`; smoke run: 6/6
  interventions supported.

## Next step

Stop: Phase 2 complete; Phase 3 requires explicit authorization.
