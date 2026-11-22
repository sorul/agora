# Ágora

Local platform where simulated spokespeople of Spanish political parties
debate a question in real time. Phase 1 runs a full multi-agent debate
with dynamic turns, token streaming, a stop control and a budget guard.
Phase 2 adds a **documentary mode**: spokespeople ground their turns in
documents you upload (PDF, TXT, Markdown, DOCX), indexed and searched
entirely on your machine, and every intervention shows validated
citations. Phase 2.1 ships a single catalog of seven real Spanish
parties, each with an application-defined color. A fake LLM is
the default: no API keys, no network, no cost.

| Mode | What speakers use | What the UI shows |
|------|-------------------|-------------------|
| `simulation` (default) | Their persona only | "Modo simulación", every statement labelled "Declaración simulada" |
| `documentary` | Passages retrieved from your local documents | Evidence status per intervention, citations with file/page/section, `[sin verificar]` highlighted |

> Parties are real; their spokespeople are **simulated**, never real
> politicians or official representatives. A party's position is only
> stated when a local document associated with that party supports it.
> Documentary mode shows what the documents *declare*; Ágora does not
> fact-check them (that is Phase 3).

## Prerequisites

| Tool | Version |
|------|---------|
| Python | 3.12–3.15 |
| Poetry | 2.x |
| Node.js + npm | 22.12+ (Vite 8) |
| Disk / RAM for documentary mode | ~0.5 GB for the embedding model, ~1.3 GB RSS for the backend |

Tested on WSL2 (Linux).

## Install

```bash
poetry install
cd frontend && npm install
```

## Run

From the repository root, `make dev` starts the backend and the frontend
in one terminal (Ctrl+C stops both); `make help` lists the other
commands (`install`, `back`, `front`, `test`, `check`). Equivalent manual
commands, in two terminals:

```bash
# 1. Backend on http://127.0.0.1:8000 (fake LLM, visible streaming)
AGORA_FAKE_STREAM_DELAY_SECONDS=0.05 \
  poetry run uvicorn --factory agora.api.app:create_app

# 2. Frontend on http://localhost:5173 (proxies /api and /ws)
cd frontend && npm run dev
```

The embedding model (`intfloat/multilingual-e5-small`, ~471 MB) is
downloaded from the Hugging Face hub into `data/models/` the **first time
a document is uploaded**, never at startup. After that first fetch, set
`AGORA_EMBEDDING_LOCAL_FILES_ONLY=true` to forbid any further hub access;
inference is always local on the CPU.

## Run a FakeLLM debate

**From the UI:** open `http://localhost:5173`, write a question, select at
least two parties, adjust the limits if needed and press **Crear debate**.
The debate starts automatically. The **Moderación** panel pauses and
resumes it (**Pausar** / **Reanudar**), stops it for good (**Detener
debate**, then confirm), sends a message to every party or a question to
one, changes the topic and raises the budget. Every action waits for the
server's confirmation. If the backend restarts, the page reconnects on
its own (press **Reintentar** if it gives up); a debate cut by a crash
shows as **Interrumpido** and can be resumed explicitly.

**Without the UI:**

```bash
# List parties and create a debate with the first two
curl -s localhost:8000/api/parties
curl -s -X POST localhost:8000/api/debates \
  -H 'Content-Type: application/json' \
  -d '{"question": "¿Debe ampliarse el transporte público?",
       "party_ids": ["<party-id-1>", "<party-id-2>"],
       "config": {"max_words_per_intervention": 120}}'

# Connect with any WebSocket client (e.g. websocat), then type the
# start command and watch the events
websocat ws://localhost:8000/ws/debates/<debate-id>
{"type": "start"}
```

The socket first sends a `debate.snapshot`, then `round.*`,
`intervention.*`, `cost.updated` and `debate.status` events. A debate has
no round or turn limit: the moderator closes the current round (the
question) with `{"type": "end_round"}` (its verification runs and, while running, the
next round starts; when paused the debate stays paused so you can set the
next question before resuming) and ends the debate with `{"type": "stop"}`. Debates left
`running` by a crash become `interrupted` at the next startup; they are
never resumed automatically.

Moderator commands (one JSON object per line) may carry a `command_id`
and get a `command.accepted` / `command.rejected` reply (see
`docs/architecture.md`, "Moderator command protocol"):

```json
{"type": "pause", "command_id": "c-1"}
{"type": "resume", "command_id": "c-2"}
{"type": "moderator_message", "command_id": "c-3", "payload": {"text": "¿Cómo se financia?", "addressed_to": "<party-id>"}}
{"type": "change_topic", "command_id": "c-4", "payload": {"topic": "Vivienda"}}
{"type": "set_budget", "command_id": "c-5", "payload": {"max_cost_eur": 2.5}}
```

The highest budget a command may set is `AGORA_MAX_BUDGET_EUR`
(default `100`, listed in `.env.example`).

Since Phase 4.1:

- Resending a `command_id` (after a disconnect or a restart) replays the
  stored reply; the command is never applied twice.
- A message with `addressed_to` is a directed question that always ends
  `answered`, `cancelled` (debate stopped or failed) or `unanswerable`.
  The debate detail lists them in `directed_questions` and the socket sends
  `question.updated`.
- A speaker's correction of its own contradicted claim is written in
  plain words; it counts only through a trailing metadata block that is
  never shown nor stored in the text. A turn and its corrections are
  stored together, so a crash never leaves one without the other.

## Run a documentary debate

1. **Upload documents.** In the UI press **Documentos**, pick a file and
   (optionally) the party it belongs to. Without the UI:

   ```bash
   curl -s -F 'file=@programa.pdf' --form-string 'party_id=<party-id>' \
     localhost:8000/api/documents
   ```

2. **Create the debate** with mode **Documental** (UI) or
   `"config": {"grounding_mode": "documentary"}` (API). It needs at least
   one indexed document, otherwise the API answers `422`.
3. **Run it** as above. Each completed intervention carries
   `evidence_status` (`supported`, `unsupported`, `no_evidence`) and its
   `citations`; open a citation to load the exact passage.

### Document management

| Action | Endpoint | Behaviour |
|--------|----------|-----------|
| Upload | `POST /api/documents` (`file`, `party_id?`, `source_type?`) | `201` created/updated, `200` unchanged or failed (failure stored with a Spanish reason), `409` duplicate content under another name, `413` too large, `415` unsupported format |
| List | `GET /api/documents` | Status, chunk count, embedding space, `stale` flag |
| Reindex | `POST /api/documents/{id}/reindex` | Re-embeds from the managed copy; `410` if that copy is gone |
| Delete | `DELETE /api/documents/{id}` | Removes vectors, row and managed copy |
| Passage | `GET /api/documents/{id}/chunks/{chunk_id}` | The cited text with page/section |

Re-uploading the same file name for the same party updates that document
(identical bytes are a no-op). Originals are never modified: Ágora keeps
a read-only copy under `data/documents/`. Scanned PDFs without a text
layer are rejected (no OCR).

## Checks

```bash
poetry run pytest -q
poetry run ruff check . && poetry run ruff format --check .
poetry run mypy
cd frontend && npm run typecheck && npm test && npm run build && npm run lint
```

The test suite never touches the network: it uses the fake LLM, a
deterministic hashing embedder and Qdrant on temporary paths, and a
suite-wide guard refuses non-loopback sockets and real model loads. The
real-model tests are opt-in:

```bash
AGORA_RUN_MODEL_TESTS=1 poetry run pytest -q tests/knowledge/test_embeddings.py
# Reuse an existing sentence-transformers cache, offline:
AGORA_RUN_MODEL_TESTS=1 AGORA_TEST_MODELS_DIR=<cache-dir> \
  AGORA_EMBEDDING_LOCAL_FILES_ONLY=true poetry run pytest -q -k real
```

## Party catalog (Phase 2.1)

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
  branding. The UI pairs every color with the party name or handle and
  picks black or white text by WCAG contrast (≥ 4.5:1).
- **Spokespeople are simulated.** Each is named after its party and only
  differs in communication style (structure and tone, no ideology).
- **Any subset of two or more parties** can debate; speakers interpellate
  each other with the handle (`@FA`, case-sensitive).
- **Political accuracy rules:**

  | Mode | Rule |
  |------|------|
  | Simulation | No documented positions exist: every stance is a labelled `[hipotético]` argument, never the party's official position. |
  | Documentary | A party's position needs a citation to a document associated with *that* party (`party_id` at upload; filenames never count). Other parties' documents may be cited as such. Missing documentation is said explicitly («No consta documentación de … sobre este punto»), and absence of evidence is not absence of a position. Hypothetical arguments stay labelled `[hipotético]`. |

- **One catalog only**: the real parties above, also used by the tests.
  Party rows stored earlier (such as the old fictional test parties) are
  never deleted, so older debates still open, but they are not offered
  for new debates or documents (`Partido no disponible: <id>`).
- **Extend the catalog** by adding an entry to
  `src/agora/personas/fixtures/real_parties.json` (party `id`, `name`,
  unique `acronym` matching `^[A-Z][A-Z0-9]{1,9}$`, `#RRGGBB` `color`,
  and a spokesperson `portavoz-<id>` whose `display_name` is the party
  name). Order in the file is the order in the UI; the next start seeds
  it. Ids, handles and spokesperson ids must be unique.

## Configuration

Settings come from `AGORA_*` environment variables or a local `.env`
(never committed). Use `AGORA_LLM_BACKEND=litellm` plus a provider key
(e.g. `OPENAI_API_KEY`, `GEMINI_API_KEY`) only when you intend real, paid
calls; every call is budget-guarded per debate. Provider keys are read by
litellm from the process environment, which Agora's settings do not fill
from `.env`: `make dev` / `make back` export `.env` for you; when starting
uvicorn by hand, run `set -a; source .env; set +a` first. Start from the template:
`cp .env.example .env`.

Phase 2 and 2.1 settings (all optional):

| Variable | Default | Meaning |
|----------|---------|---------|
| `AGORA_EMBEDDING_BACKEND` | `sentence_transformers` | `hashing` is a deterministic dev/test backend with poor semantics |
| `AGORA_EMBEDDING_MODEL` | `intfloat/multilingual-e5-small` | Local sentence-transformers model |
| `AGORA_EMBEDDING_LOCAL_FILES_ONLY` | `false` | `true` forbids hub downloads (use after the first fetch) |
| `AGORA_EMBEDDING_DEVICE` | `cpu` | Torch device |
| `AGORA_EMBEDDING_BATCH_SIZE` | `32` | Passages per encode batch |
| `AGORA_HASHING_EMBEDDING_DIMENSION` | `256` | Vector size of the hashing backend |
| `AGORA_MAX_UPLOAD_BYTES` | `20971520` | Upload limit (20 MiB) |
| `AGORA_CHUNK_SIZE` | `1000` | Characters per chunk |
| `AGORA_CHUNK_OVERLAP` | `150` | Overlap between chunks (< chunk size) |
| `AGORA_RETRIEVAL_TOP_K` | `6` | Passages per turn, at most |
| `AGORA_RETRIEVAL_MIN_SCORE` | `0.82` | Cosine floor, calibrated for e5-small; recalibrate when the model changes |
| `AGORA_RETRIEVAL_MAX_CONTEXT_CHARS` | `4000` | Evidence characters per turn (≥ chunk size) |

`AGORA_WEB_SEARCH_ENABLED` exists only to be rejected: web search is not
implemented. Lines to append to `.env.example`:

```dotenv
# Phase 2: local documents and embeddings (inference is always local)
AGORA_EMBEDDING_BACKEND=sentence_transformers
AGORA_EMBEDDING_MODEL=intfloat/multilingual-e5-small
# Set to true after the first model download to forbid hub access
AGORA_EMBEDDING_LOCAL_FILES_ONLY=false
AGORA_EMBEDDING_DEVICE=cpu
AGORA_EMBEDDING_BATCH_SIZE=32
AGORA_MAX_UPLOAD_BYTES=20971520
AGORA_CHUNK_SIZE=1000
AGORA_CHUNK_OVERLAP=150
AGORA_RETRIEVAL_TOP_K=6
# Calibrated for multilingual-e5-small; recalibrate if the model changes
AGORA_RETRIEVAL_MIN_SCORE=0.82
AGORA_RETRIEVAL_MAX_CONTEXT_CHARS=4000
```

## Learn more

[docs/architecture.md](docs/architecture.md): modules, cost layer, turn
rules, WebSocket protocol, the knowledge pipeline, the embedding model,
settings and known limitations.
