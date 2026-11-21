"""Local observability: structured logs and the diagnostic debate trace.

Nothing here leaves the machine: logs go to the console and a rotated
local file, traces to the application database.
"""

from agora.observability.context import (
  CORRELATION_KEYS,
  bind_log_context,
  current_log_context,
)
from agora.observability.llm import (
  LLM_LOGGER_NAME,
  log_llm_cache_hit,
  log_llm_event,
  provider_of,
)
from agora.observability.logging_setup import (
  ConsoleFormatter,
  DroppingQueueHandler,
  JsonFormatter,
  LoggingRuntime,
  configure_logging,
  shutdown_logging,
)
from agora.observability.redaction import (
  REDACTED,
  content_summary,
  redact,
  redact_text,
)
from agora.observability.trace import (
  TraceEvent,
  TraceKind,
  TraceRecorder,
  TraceStore,
)

__all__ = [
  'CORRELATION_KEYS',
  'LLM_LOGGER_NAME',
  'REDACTED',
  'ConsoleFormatter',
  'DroppingQueueHandler',
  'JsonFormatter',
  'LoggingRuntime',
  'TraceEvent',
  'TraceKind',
  'TraceRecorder',
  'TraceStore',
  'bind_log_context',
  'configure_logging',
  'content_summary',
  'current_log_context',
  'log_llm_cache_hit',
  'log_llm_event',
  'provider_of',
  'redact',
  'redact_text',
  'shutdown_logging',
]
