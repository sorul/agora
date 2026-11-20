"""Structured diagnostics of LLM calls (events `llm.*`).

`MeteredLLMClient`, the single choke point of every LLM call, emits:

- `llm.call.started` (DEBUG) once the worst case is reserved and the
  `pending` ledger row is written;
- `llm.call.completed` (INFO) with the provider usage (or the estimate);
- `llm.call.failed` / `llm.call.timeout` (WARNING) with the error type;
- `llm.call.cancelled` (INFO) when the task was cancelled or the consumer
  closed the stream early.

Callers that answer from a cache without calling the client emit
`llm.cache.hit` through `log_llm_cache_hit`, so cache statistics exist.

Events carry model, provider, purpose, attribution, token counts, costs
(EUR, plain decimal strings), latency and accounting status. They never
carry prompt or reply text, provider error messages or keys: the JSON
formatter redacts secret-looking values on top of that.
"""

import logging
from collections.abc import Mapping

LLM_LOGGER_NAME = 'agora.llm.calls'
_logger = logging.getLogger(LLM_LOGGER_NAME)

__all__ = [
  'LLM_LOGGER_NAME',
  'log_llm_cache_hit',
  'log_llm_event',
  'provider_of',
]


def provider_of(model: str) -> str:
  """The provider of a LiteLLM model id (its `provider/` prefix).

  Ids without a prefix are reported as `unknown` rather than guessed.
  """
  prefix, separator, _ = model.partition('/')
  return prefix if separator and prefix else 'unknown'


def log_llm_event(event: str, level: int, fields: Mapping[str, object]) -> None:
  """Emit one `llm.*` event; `fields` become JSON fields."""
  model = fields.get('model', '')
  purpose = fields.get('purpose', '')
  _logger.log(
    level,
    '%s model=%s purpose=%s',
    event,
    model,
    purpose,
    extra={'event': event, **fields},
  )


def log_llm_cache_hit(
  cache: str,
  *,
  purpose: str,
  agent_id: str,
  model: str,
  debate_id: str | None = None,
) -> None:
  """Record an answer served from `cache` instead of an LLM call."""
  fields: dict[str, object] = {
    'cache': cache,
    'cache_hit': True,
    'model': model,
    'provider': provider_of(model),
    'purpose': purpose,
    'agent_id': agent_id,
  }
  if debate_id is not None:
    fields['debate_id'] = debate_id
  log_llm_event('llm.cache.hit', logging.INFO, fields)
