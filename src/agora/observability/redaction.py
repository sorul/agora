"""Keep secrets and long content out of logs and traces.

`redact` returns a copy of a value with secret-looking keys masked and
provider keys or bearer tokens removed from strings, recursively.
`content_summary` describes a text (length and a short hash) without
including it, unless content logging is explicitly enabled.
"""

import hashlib
import re
from collections.abc import Mapping
from typing import Any

REDACTED = '[REDACTED]'

# Substrings that mark a key as secret. Token *counts* (`prompt_tokens`,
# `max_tokens`) stay visible: only `token` and `*_token` are secret.
_SECRET_KEY_PARTS = (
  'api_key',
  'apikey',
  'api-key',
  'authorization',
  'password',
  'passwd',
  'secret',
  'credential',
  'cookie',
)
_SECRET_VALUE = re.compile(
  r'(?:sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{16,}'
  r'|AIza[0-9A-Za-z_\-]{20,}'
  r'|gh[pousr]_[A-Za-z0-9]{20,}'
  r'|xai-[A-Za-z0-9]{20,}'
  r'|(?i:bearer)\s+[A-Za-z0-9._\-+/=]+)'
)
_MAX_DEPTH = 8

# Process-wide default of `content_summary`, set by `configure_logging`.
_log_content = False


def set_log_content(enabled: bool) -> None:
  global _log_content
  _log_content = enabled


def is_secret_key(key: str) -> bool:
  lowered = key.lower()
  if lowered == 'token' or lowered.endswith(('_token', '-token')):
    return True
  return any(part in lowered for part in _SECRET_KEY_PARTS)


def redact_text(text: str) -> str:
  return _SECRET_VALUE.sub(REDACTED, text)


def redact(value: Any, *, _depth: int = 0) -> Any:
  """A redacted copy of `value` (dicts, lists, tuples and strings)."""
  if _depth > _MAX_DEPTH:
    return '…'
  if isinstance(value, str):
    return redact_text(value)
  if isinstance(value, Mapping):
    return {
      str(k): REDACTED
      if is_secret_key(str(k))
      else redact(v, _depth=_depth + 1)
      for k, v in value.items()
    }
  if isinstance(value, list | tuple | set | frozenset):
    return [redact(v, _depth=_depth + 1) for v in value]
  return value


def content_summary(
  text: str, *, log_content: bool | None = None, limit: int = 200
) -> dict[str, Any]:
  """Length and hash of `text`; a redacted preview only when enabled.

  Prompts, passages and interventions are never logged in full: with
  `log_content` (default: `AGORA_LOG_CONTENT`, off) a preview of at most
  `limit` characters is added.
  """
  summary: dict[str, Any] = {
    'chars': len(text),
    'sha256': hashlib.sha256(text.encode()).hexdigest()[:12],
  }
  enabled = _log_content if log_content is None else log_content
  if enabled:
    preview = redact_text(text[:limit])
    summary['preview'] = preview + '…' if len(text) > limit else preview
  return summary
