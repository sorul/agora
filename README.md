# Ágora

**Explore political arguments, follow the evidence, and moderate the
conversation.**

Ágora is a local platform for real-time debates between simulated
spokespeople of Spanish political parties. Upload documents, choose a
question and the participants, and guide the debate yourself. Inspect
the cited passages and fact-checks as the conversation unfolds.

> Parties are real; their spokespeople are **simulated**, never real
> politicians or official representatives. A party's position is only
> stated when a local document associated with that party supports it.

### What you can do

- **Ground the discussion:** index PDF, TXT, Markdown and DOCX documents
  locally, and follow citations back to their passages.
- **Stay in control:** pause, ask questions, change the topic or budget,
  and decide when to end a round or debate.
- **Inspect the evidence:** review fact-checks, corrections and
  unresolved contradictions, not just the transcript.
- **Return to your work:** search debate history, explore costs and
  analytics, and export finished debates as Markdown or JSON.

The default fake LLM provides deterministic demo responses without API
keys or paid model calls. Real model providers and web search are optional
and may incur charges. The embedding model is downloaded on the first
document upload; document indexing and retrieval then run locally.

## Quick start

Install the prerequisites below, then run:

```bash
make install
cp .env.example .env  # optional; defaults work for the demo
make dev
```

Open **http://localhost:5173**, upload a document in **Documentos**, then
create a debate in **Nuevo debate** with a question and at least two
parties. The first upload downloads the embedding model (~471 MB).

[Setup details](#prerequisites) · [LLM providers](#llm-providers) ·
[Documents](#documents) · [Debates](#debates) ·
[Configuration](#configuration) · [Architecture](docs/architecture.md)

## Prerequisites

| Tool | Version |
|------|---------|
| Python | 3.12–3.15 |
| Poetry | 2.x |
| Node.js + npm | 22.12+ (Vite 8) |
| Disk / RAM | ~0.5 GB for the embedding model, ~1.3 GB RSS for the backend |

Tested on WSL2 (Linux).

## Install

```bash
make install          # or: poetry install && (cd frontend && npm install)
cp .env.example .env  # optional; every setting has a default
```

## Run

| Command | What it does |
|---------|--------------|
| `make dev` | Backend on `http://127.0.0.1:8000` and frontend on `http://localhost:5173` in one terminal (Ctrl+C stops both) |
| `make back` | Backend only |
| `make front` | Frontend only (proxies `/api` and `/ws` to the backend) |
| `make help` | Lists the other commands (`install`, `stop`, `test`, `check`) |

`make dev` and `make back` export `.env` into the process environment
(provider keys are read from there) and set
`AGORA_FAKE_STREAM_DELAY_SECONDS=0.05` so fake streaming is visible
(`make back STREAM_DELAY=0` to turn it off). Starting the backend by
hand:

```bash
set -a; source .env; set +a   # only if you use provider keys
poetry run uvicorn --factory agora.api.app:create_app
cd frontend && npm run dev
```

The embedding model (`intfloat/multilingual-e5-small`, ~471 MB) is
downloaded from the Hugging Face hub into `data/models/` the **first
time a document is uploaded**, never at startup. After that, set
`AGORA_EMBEDDING_LOCAL_FILES_ONLY=true` to forbid further hub access;
inference is always local on the CPU.

## LLM providers

| Backend | Setting | Models offered |
|---------|---------|----------------|
| FakeLLM (default) | `AGORA_LLM_BACKEND=fake` | `fake/debate`: deterministic text, no keys, no network, free (price `AGORA_FAKE_PRICE_USD_PER_1K_TOKENS`, default `0`) |
| LiteLLM | `AGORA_LLM_BACKEND=litellm` | The curated Gemini profiles: `gemini/gemini-flash-lite-latest`, `gemini/gemini-flash-latest` (recommended), `gemini/gemini-pro-latest` |

To use Gemini, put this in `.env` and start with `make dev`:

```dotenv
AGORA_LLM_BACKEND=litellm
AGORA_DEFAULT_MODEL=gemini/gemini-flash-latest
GEMINI_API_KEY=<your key>
```

Other LiteLLM providers work by setting `AGORA_DEFAULT_MODEL` to a
LiteLLM model id (for example `openai/<model>`) and that provider's key
variable (for example `OPENAI_API_KEY`); such a model gets generic word
limits, not a curated profile. A model without a known price (LiteLLM's
price table or `AGORA_PRICE_OVERRIDES_USD_PER_1K_TOKENS`) is refused
(`pricing_unavailable`). Role models can differ from the debate's model:
`AGORA_FACT_CHECK_MODEL`, `AGORA_COORDINATOR_MODEL`,
`AGORA_SUMMARY_MODEL`, `AGORA_CLAIM_EXTRACTION_MODEL`. Real calls are
paid; every call is checked against the debate's budget first.
Credentials live only in `.env` (never committed, never shown in the UI).

## Documents

Every debate is documentary: creating one needs at least one indexed
document. In **Documentos**, pick a file and, optionally, the party it
belongs to (only a party's own documents prove its position), its dates,
version and title. Without the UI:

```bash
curl -s -F 'file=@programa.pdf' --form-string 'party_id=<party-id>' \
  localhost:8000/api/documents
```

| Action | Endpoint | Behaviour |
|--------|----------|-----------|
| Upload | `POST /api/documents` (`file`, `party_id?`, `source_type?`, dates, version, title) | `201` created/updated, `200` unchanged or failed (failure stored with a Spanish reason), `409` duplicate content under another name, `413` too large, `415` unsupported format |
| List | `GET /api/documents` | Status, chunk count, embedding space, `stale` flag, origin |
| Edit metadata | `PATCH /api/documents/{id}/metadata` | Dates, version, source title |
| Reindex | `POST /api/documents/{id}/reindex` | Re-embeds from the managed copy; `410` if that copy is gone |
| Delete | `DELETE /api/documents/{id}` | Removes vectors, row and managed copy |
| Passage | `GET /api/documents/{id}/chunks/{chunk_id}` | The cited text with page/section |

Re-uploading the same file name for the same party updates that
document (identical bytes are a no-op). Originals are never modified:
Ágora keeps a read-only copy under `data/documents/`. Scanned PDFs
without a text layer are rejected (no OCR).

## Debates

In **Nuevo debate**, write a question, pick two or more parties and set:

| Setting | Default |
|---------|---------|
| Words per intervention | The model's default, within its range |
| Budget (EUR) | `1.0`; raisable during the debate up to `AGORA_MAX_BUDGET_EUR` (`100`) |
| Model | `AGORA_DEFAULT_MODEL` |
| «Verificación de hechos» | On |
| «Intervenciones recientes en memoria» | `10` turns in full; older ones through «Resúmenes de memoria» (on) |
| «Aperturas en paralelo» | On: the round-1 openings are generated at once |
| «Pausar automáticamente tras cada intervención» | On: the debate pauses after every turn until you press **Reanudar** |
| «Búsqueda web externa (opcional)» | Off; available only when a search provider is configured |

New-debate defaults can be changed in **Configuración**. A debate has
no round or turn limit: you close the current round (its question) with
**Terminar ronda** and end the debate with **Detener debate**. Each
completed intervention carries its evidence status and citations; open a
citation to see the exact passage. `[sin verificar]` marks claims
without a valid citation.

## Moderation

The **Moderación** panel pauses and resumes (**Pausar** /
**Reanudar**), ends the round, stops the debate for good (**Detener
debate**, then confirm), sends a message to every party or a directed
question to one, changes the topic and changes the budget. Every action
waits for the server's confirmation and is never applied twice. If the
backend restarts, the page reconnects on its own (press **Reintentar**
if it gives up); a debate cut by a crash shows as **Interrumpido** and
is resumed only when you ask.

Without the UI, create a debate with `POST /api/debates` and drive it
over the WebSocket (`websocat ws://localhost:8000/ws/debates/<id>`):

```json
{"type": "start"}
{"type": "pause", "command_id": "c-1"}
{"type": "resume", "command_id": "c-2"}
{"type": "moderator_message", "command_id": "c-3", "payload": {"text": "¿Cómo se financia?", "addressed_to": "<party-id>"}}
{"type": "change_topic", "command_id": "c-4", "payload": {"topic": "Vivienda"}}
{"type": "set_budget", "command_id": "c-5", "payload": {"max_cost_eur": 2.5}}
{"type": "end_round"}
{"type": "stop"}
```

The socket sends a `debate.snapshot` first, then live events; commands
with a `command_id` get `command.accepted` / `command.rejected`. See
`docs/architecture.md` for the full protocol.

## Fact-checking

After each round an independent verifier extracts the round's claims and
assesses them against the indexed documents only (and, in web search
debates, external sources under stricter rules). Each finding shows its
verdict, uncertainty, explanation and evidence; spokespeople are asked
to correct contradicted claims in later turns, and **Contradicciones
pendientes** lists the open ones. If a verification fails, the debate
waits for **Reintentar verificación** or **Continuar sin verificar**.
Turn it off per debate with «Verificación de hechos».

## History

**Historial** lists every debate (title, parties, date, status, rounds,
interventions, cost, duration, model). Search by title or topic, filter
by parties (all selected must take part), status and creation dates,
sort by date, duration or cost, and page through the results. Per
debate:

- **Abrir**: read-only review of the transcript, citations,
  verifications, corrections, challenges and costs. Opening never starts
  or resumes a debate and makes no LLM call.
- **Renombrar**: the default title is the creation date
  (`Debate DD/MM/YYYY HH:MM`).
- **Duplicar configuración**: a new debate with the same question,
  parties and settings (no content).
- **Eliminar**: after confirmation, deletes the debate and everything it
  owns; documents, parties and other debates stay. Running, paused or
  interrupted debates must be stopped first.

## Exports

Ended debates (stopped or failed) export from the history as
**Exportar Markdown** (Spanish headings) or **Exportar JSON** (English
identifiers, `schema_version: 1`): configuration, parties, models,
transcript in order, challenges, verifications, corrections, unresolved
contradictions, sources, costs and timestamps, under the
simulated-spokespeople notice. Sources stay traceable even after a
document is deleted. Exports hold no credentials and call no LLM.

**Exportar diagnóstico** (diagnostics panel of a debate, any status)
downloads a JSON with rounds, trace events, moderator commands, the
call ledger, search requests, analytics, retrieval logs and errors,
without prompts, document or transcript text, model reasoning or
credentials. Attach it when reporting a problem.

API: `GET /api/debates/{id}/export?format=markdown|json` and
`GET /api/debates/{id}/diagnostics/export`.

## Analytics

**Analítica** shows a global summary (spend, tokens, calls, cost by
model and role, averages over completed debates) and, for a chosen
debate, cost by party, role and round, latency, retrieval and
verification-cache metrics. Everything is computed from stored records
without LLM calls. Costs are Agora's estimates from its price table:
"reported" uses the usage the provider returned, "estimated" covers
calls without it; the provider's actual bill is not available. API:
`GET /api/analytics`, `GET /api/debates/{id}/analytics`.

## Configuration

Settings are `AGORA_*` environment variables or lines in a local `.env`
(never committed); the full list with defaults is in
`docs/architecture.md` ("Settings"). **Configuración** changes the
non-sensitive ones without editing `.env`:

1. An explicit value in the environment or `.env` wins and locks the
   entry («Fijado en .env», read-only).
2. Otherwise a value saved in **Configuración** applies.
3. Otherwise the built-in default.

Application entries marked «Requiere reiniciar» take effect at the next
start («Pendiente de reinicio» until then); new-debate defaults apply at
once. Credentials (API keys) are never shown or stored there: they
belong in `.env` only, which Ágora never writes.

## Optional web search

Disabled by default, behind two switches:

1. **Server**: `AGORA_SEARCH_PROVIDER` in `.env`. `none` (default)
   builds no search adapter, so no debate can reach the web. `fake`
   returns canned results for tests and demos (no network, fake price).
   `perplexity` uses the [Perplexity Search API](https://docs.perplexity.ai/guides/search-quickstart)
   (real, paid: USD 0.005 per successful request, reserved on the debate
   budget) and needs `AGORA_SEARCH_API_KEY` in `.env`; startup fails
   without it.
2. **Debate**: «Búsqueda web externa (opcional)», accepted only when
   the server has a provider.

When enabled, a spokesperson searches only when the local documents
give too little evidence, or when it says they do not cover the question
(«no consta…»): then the turn is written again with the web results.
The fact-checker searches only for factual claims
without local evidence or with figures or legal references. External
content is treated as untrusted data: sanitized, never followed as
instructions, cited as `[Wn]` apart from local citations, and never
enough on its own to prove a party's position. Searches are limited per
debate and per intervention (`AGORA_SEARCH_MAX_*`) and their price is
reserved in the debate's budget before each request. External sources
are stored with the debate, apart from the document corpus; one joins
the corpus only when you press **Añadir al corpus local** and confirm
(only its stored excerpt is added).

## Logs and troubleshooting

- Logs are JSON lines in `data/logs/agora.log` (`AGORA_LOG_DIR`),
  rotated at 10 MiB with 5 backups. Prompts and document text are
  logged only as length + hash unless `AGORA_LOG_CONTENT=true`.
  `AGORA_LOG_LEVEL=DEBUG` adds detail; `AGORA_LOG_JSON_CONSOLE=true`
  copies the JSON to the console.
- The diagnostics panel of a debate shows usage, coordinator decisions
  and warnings; **Exportar diagnóstico** saves them as JSON.
- `make dev` reports a port held by another program instead of killing
  it; `make stop` stops previous Ágora servers.
- Only one backend may use a data directory (the local Qdrant index is
  locked by one process).
- A debate paused for its budget (`budget_exhausted`) continues once you
  raise the budget and press **Reanudar**; a model refused with
  `pricing_unavailable` needs a price override.

## Backup and recovery

All local data lives under `data/` (`AGORA_DATA_DIR`):

| Path | Content |
|------|---------|
| `agora.db` | SQLite database: debates, transcripts, verifications, costs, external sources, saved settings |
| `checkpoints.db` | LangGraph checkpoints used to resume paused or interrupted debates |
| `qdrant/` | Local vector index of the documents |
| `documents/` | Read-only copies of the uploaded documents |
| `models/` | Embedding model cache (can be downloaded again) |
| `logs/` | Log files |

To back up, stop the app (`make stop` or Ctrl+C) and copy `data/` (at
least `agora.db`, `checkpoints.db`, `qdrant/` and `documents/`, together,
so they stay consistent). To restore, stop the app, copy the backup back
into place and start it again; database migrations apply automatically
at startup. Debates left running by a crash come back as
**Interrumpido** and are never resumed automatically. A document whose
vectors are missing can be rebuilt with **Reindexar** from its managed
copy.

## Checks

```bash
poetry run pytest -q
poetry run ruff check . && poetry run ruff format --check .
poetry run mypy
cd frontend && npm run typecheck && npm test && npm run build && npm run lint
```

The test suite never touches the network: it uses the fake LLM, the fake
search provider, a deterministic hashing embedder and Qdrant on
temporary paths, and a suite-wide guard refuses non-loopback sockets and
real model loads. Real-model tests are opt-in:

```bash
AGORA_RUN_MODEL_TESTS=1 poetry run pytest -q tests/knowledge/test_embeddings.py
```

## Party catalog

| Party | Handle | Color |
|-------|--------|-------|
| PSOE | `@PSOE` | `#E30613` |
| PP | `@PP` | `#0056A6` |
| Podemos | `@PODEMOS` | `#6E2C91` |
| Frente Amplio | `@FA` | `#E75480` |
| Vox | `@VOX` | `#63BE21` |
| SALF | `@SALF` | `#795548` |
| Democracia 21 | `@D21` | `#F4C430` |

- **Colors are defined by the application**, not official party
  branding; the UI pairs every color with the party name or handle and
  picks black or white text by WCAG contrast (≥ 4.5:1).
- **Spokespeople are simulated**, named after their party, and differ
  only in communication style. Any subset of two or more parties can
  debate; speakers interpellate each other with the handle (`@FA`).
- A party's position needs a citation to a document associated with
  *that* party; missing documentation is said explicitly («No consta
  documentación de … sobre este punto»), and absence of evidence is not
  absence of a position.
- **Extend the catalog** in
  `src/agora/personas/fixtures/real_parties.json` (party `id`, `name`,
  unique `acronym` matching `^[A-Z][A-Z0-9]{1,9}$`, `#RRGGBB` `color`,
  and a spokesperson `portavoz-<id>` whose `display_name` is the party
  name); the next start seeds it.

## Learn more

[docs/architecture.md](docs/architecture.md): modules, cost layer, turn
rules, WebSocket protocol, knowledge pipeline, fact-checking, history,
exports, analytics, web search, settings and known limitations.
