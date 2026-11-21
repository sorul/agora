"""Correlation ids bound to the current task through `contextvars`.

`bind_log_context(debate_id=..., agent_id=...)` binds ids for the rest
of the block (nested blocks add to the outer ids and restore them on
exit). asyncio copies the context into each new task, so ids bound in a
debate task never leak into another debate's task.

Rounds are keyed by debate and number, so `round_id` carries the round
number as text.
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from types import MappingProxyType

CORRELATION_KEYS = (
  'debate_id',
  'round_id',
  'intervention_id',
  'agent_id',
  'request_id',
  'command_id',
  'llm_call_id',
)

_EMPTY: Mapping[str, str] = MappingProxyType({})
_context: ContextVar[Mapping[str, str]] = ContextVar(
  'agora_log_context', default=_EMPTY
)


@contextmanager
def bind_log_context(**ids: object) -> Iterator[None]:
  """Bind correlation ids for the block; `None` values are skipped."""
  unknown = set(ids) - set(CORRELATION_KEYS)
  if unknown:
    raise ValueError(f'unknown correlation keys: {sorted(unknown)}')
  merged = dict(_context.get())
  merged.update({k: str(v) for k, v in ids.items() if v is not None})
  token = _context.set(MappingProxyType(merged))
  try:
    yield
  finally:
    _context.reset(token)


def current_log_context() -> dict[str, str]:
  """A copy of the ids bound in the current context."""
  return dict(_context.get())
