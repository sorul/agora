"""Diagnostic event trace of a debate: an operational record, not the
transcript.

`TraceRecorder.record` stores one small event (kind, round, agent,
intervention, a bounded JSON payload) through a `TraceStore` that it
opens lazily on first use. It is fail-safe: any store error is logged
(`trace.write_failed`) and counted, `record` returns `False` and the
debate goes on; the next event reopens the store. Payloads are redacted
and bounded (`max_payload_bytes`); callers never pass transcript text.

The SQLite store (`persistence.sqlite.trace_repository`) writes on a
connection of its own, so a trace write can never commit or roll back a
debate run's open transaction.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from agora.observability.redaction import redact

__all__ = [
  'DEFAULT_MAX_PAYLOAD_BYTES',
  'TraceEvent',
  'TraceKind',
  'TraceRecorder',
  'TraceStore',
  'bound_payload',
]

TraceKind = Literal[
  'speaker_selected',
  'moderator_command',
  'challenge',
  'topic_changed',
  'retrieval',
  'verification',
  'memory_updated',
  'budget_paused',
  'execution_failed',
  'openings_batch',
  'repetition',
]

DEFAULT_MAX_PAYLOAD_BYTES = 4096
_MAX_STRING_CHARS = 256

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TraceEvent:
  debate_id: str
  kind: TraceKind
  ts: datetime
  round_number: int | None = None
  intervention_id: str | None = None
  agent_id: str | None = None
  payload: Mapping[str, Any] = field(default_factory=dict)
  # Assigned by the store; orders a debate's events.
  id: int | None = None


class TraceStore(Protocol):
  async def append(self, event: TraceEvent) -> None: ...

  async def close(self) -> None: ...


def _shorten(value: Any, limit: int) -> Any:
  if isinstance(value, str) and len(value) > limit:
    return value[:limit] + '…'
  if isinstance(value, dict):
    return {k: _shorten(v, limit) for k, v in value.items()}
  if isinstance(value, list):
    return [_shorten(v, limit) for v in value]
  return value


def bound_payload(
  payload: Mapping[str, Any] | None, max_bytes: int
) -> dict[str, Any]:
  """A redacted payload whose JSON fits in `max_bytes`.

  Long strings are cut first; a payload still too large is replaced by
  `{'truncated': True, 'bytes': <size>}`.
  """
  limit = max(16, min(_MAX_STRING_CHARS, max_bytes // 4))
  cleaned = _shorten(redact(dict(payload or {})), limit)
  assert isinstance(cleaned, dict)
  size = len(json.dumps(cleaned, ensure_ascii=False, default=str).encode())
  if size <= max_bytes:
    return cleaned
  return {'truncated': True, 'bytes': size}


class TraceRecorder:
  """Records a debate's diagnostic events; never raises on store errors."""

  def __init__(
    self,
    open_store: Callable[[], Awaitable[TraceStore]],
    *,
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
  ) -> None:
    self._open = open_store
    self._max_payload_bytes = max_payload_bytes
    self._store: TraceStore | None = None
    self._lock = asyncio.Lock()
    self.failures = 0

  async def record(
    self,
    debate_id: str,
    kind: TraceKind,
    *,
    round_number: int | None = None,
    intervention_id: str | None = None,
    agent_id: str | None = None,
    payload: Mapping[str, Any] | None = None,
  ) -> bool:
    """Store one event; `False` (logged) when it could not be stored."""
    try:
      event = TraceEvent(
        debate_id=debate_id,
        kind=kind,
        ts=datetime.now(UTC),
        round_number=round_number,
        intervention_id=intervention_id,
        agent_id=agent_id,
        payload=bound_payload(payload, self._max_payload_bytes),
      )
      async with self._lock:
        if self._store is None:
          self._store = await self._open()
        await self._store.append(event)
    except Exception as error:
      self.failures += 1
      await self._discard_store()
      logger.warning(
        'Diagnostic trace event not stored',
        extra={
          'event': 'trace.write_failed',
          'trace_kind': kind,
          'error_type': type(error).__name__,
        },
      )
      return False
    return True

  async def close(self) -> None:
    """Close the store, if open; errors are logged, never raised."""
    await self._discard_store(log=True)

  async def _discard_store(self, *, log: bool = False) -> None:
    store, self._store = self._store, None
    if store is None:
      return
    try:
      await store.close()
    except Exception as error:
      if log:
        logger.warning(
          'Diagnostic trace store not closed cleanly',
          extra={
            'event': 'trace.close_failed',
            'error_type': type(error).__name__,
          },
        )
