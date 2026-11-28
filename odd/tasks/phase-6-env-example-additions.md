# Phase 6 — `.env.example` changes (for manual insertion)

`.env.example` is user-owned. Compared on 2026-11-27 against the copy
the user pasted and against `Settings` (`src/agora/config.py`).

## Obsolete

- `AGORA_PERSONA_CATALOG`: no longer a setting (removed before Phase 6
  in `da2a21d`, "keep a single real party catalog"); it is ignored.
  Delete its line.
- `AGORA_WEB_SEARCH_ENABLED`: removed in Phase 6 (it is not in the
  current file). Web search is enabled per debate once a provider is
  configured below.

## Not listed but optional (pre-Phase 6 settings, defaults are fine)

`AGORA_FACT_CHECK_TIMEOUT_SECONDS`, `AGORA_LLM_TEMPERATURE`,
`AGORA_LLM_TIMEOUT_SECONDS`, `AGORA_MAX_TOKENS_HEADROOM_FACTOR`,
`AGORA_PRICE_OVERRIDES_USD_PER_1K_TOKENS`, `AGORA_RETRIEVAL_OWN_PARTY_SHARE`,
`AGORA_USD_TO_EUR_RATE`, `AGORA_WORDS_TO_TOKENS_FACTOR`, and the test-only
`AGORA_FAKE_PRICE_USD_PER_1K_TOKENS`, `AGORA_FAKE_STREAM_DELAY_SECONDS`,
`AGORA_HASHING_EMBEDDING_DIMENSION`.

## Additions

```dotenv
# --- Optional web search (Phase 6) -----------------------------------
# Search provider. `none` (default) builds no search adapter at all, so
# no debate can reach the web. `fake` returns canned results for tests
# and local demos (no network, fake price). 'perplexity' uses the
# Perplexity Search API (real, paid: USD 0.005 per request, reserved on
# the debate budget) and requires AGORA_SEARCH_API_KEY.
# Accepted: none | fake | perplexity
AGORA_SEARCH_PROVIDER=none
# Perplexity API key. Never logged nor shown in the UI.
# AGORA_SEARCH_API_KEY=
# Searches allowed per debate (0-200) and per intervention or claim (0-20).
AGORA_SEARCH_MAX_PER_DEBATE=10
AGORA_SEARCH_MAX_PER_INTERVENTION=2
# Results kept per search (1-20) and excerpt size in characters (100-4000).
AGORA_SEARCH_MAX_RESULTS=5
AGORA_SEARCH_MAX_EXCERPT_CHARS=800
# Longest query sent to the provider, in characters (20-500).
AGORA_SEARCH_MAX_QUERY_CHARS=200
# Per-request timeout in seconds (>0, <=60), retries for retryable errors
# (0-5) and the base exponential backoff in seconds (0-30).
AGORA_SEARCH_TIMEOUT_SECONDS=10
AGORA_SEARCH_MAX_RETRIES=2
AGORA_SEARCH_RETRY_BACKOFF_SECONDS=0.5
# Price per request of the fake provider, in USD (>=0), reserved in the
# debate budget like a real one.
AGORA_SEARCH_FAKE_PRICE_USD_PER_REQUEST=0.005
```

The seven limit/timeout settings can also be changed from the
Configuración section (restart required); an explicit value in `.env`
wins and locks the entry there.
