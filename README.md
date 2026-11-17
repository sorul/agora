# Ágora

Local platform where fictional spokespeople of Spanish political parties
debate a question in real time. Phase 1 runs a full multi-agent debate
with dynamic turns, token streaming, a stop control and a budget guard,
using a fake LLM by default: no API keys, no network, no cost.

> Simulation mode: parties and spokespeople are fictional and statements
> are not verified against documents.

## Prerequisites

| Tool | Version |
|------|---------|
| Python | 3.12–3.15 |
| Poetry | 2.x |
| Node.js + npm | 22.12+ (Vite 8) |

Tested on WSL2 (Linux).

## Install

```bash
poetry install
cd frontend && npm install
```

## Run

Two terminals, from the repository root:

```bash
# 1. Backend on http://127.0.0.1:8000 (fake LLM, visible streaming)
AGORA_FAKE_STREAM_DELAY_SECONDS=0.05 \
  poetry run uvicorn --factory agora.api.app:create_app

# 2. Frontend on http://localhost:5173 (proxies /api and /ws)
cd frontend && npm run dev
```

## Run a FakeLLM debate

**From the UI:** open `http://localhost:5173`, write a question, select at
least two parties, adjust the limits if needed and press **Crear debate**.
The debate starts automatically; **Detener debate** stops it. If the
backend restarts, the page reconnects on its own (press **Reintentar** if
it gives up); a debate cut by a crash shows as **Interrumpido**.

**Without the UI:**

```bash
# List parties and create a debate with the first two
curl -s localhost:8000/api/parties
curl -s -X POST localhost:8000/api/debates \
  -H 'Content-Type: application/json' \
  -d '{"question": "¿Debe ampliarse el transporte público?",
       "party_ids": ["<party-id-1>", "<party-id-2>"],
       "config": {"rounds": 2}}'

# Connect with any WebSocket client (e.g. websocat), then type the
# start command and watch the events
websocat ws://localhost:8000/ws/debates/<debate-id>
{"type": "start"}
```

The socket first sends a `debate.snapshot`, then `round.*`,
`intervention.*`, `cost.updated` and `debate.status` events until the
status is `finished`. Send `{"type": "stop"}` to stop it. Debates left
`running` by a crash become `interrupted` at the next startup.

## Checks

```bash
poetry run pytest -q
poetry run ruff check . && poetry run ruff format --check .
poetry run mypy
cd frontend && npm run typecheck && npm test && npm run build && npm run lint
```

## Configuration

Settings come from `AGORA_*` environment variables or a local `.env`
(never committed). Use `AGORA_LLM_BACKEND=litellm` plus a provider key
(e.g. `OPENAI_API_KEY`) only when you intend real, paid calls; every call
is budget-guarded per debate. `.env.example` could not be created by the
tooling; its expected content is in
[docs/architecture.md](docs/architecture.md#envexample).

## Learn more

[docs/architecture.md](docs/architecture.md): modules, cost layer, turn
rules, WebSocket protocol, settings and known limitations.
