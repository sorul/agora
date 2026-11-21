"""Structured local logging: JSON lines, correlation ids, no blocking.

`configure_logging(settings)` installs one `DroppingQueueHandler` on the
root logger. The calling thread only copies the record (message
formatted, correlation ids captured from `contextvars`, exception
rendered to text) and puts it on a bounded queue without waiting; a
`QueueListener` thread writes it to:

- a size-rotated JSON-lines file `<AGORA_LOG_DIR>/agora.log` keeping
  `AGORA_LOG_BACKUP_COUNT` backups, and
- the console (stderr), human readable unless `AGORA_LOG_JSON_CONSOLE`.

When the queue is full the record is dropped and counted (never waits).
Handler errors are counted, never raised and never printed: a logging
problem must not reach debate code. An unusable log directory disables
the file only (console keeps working, with one warning).

Every record is redacted (`redaction.redact`) before it is written.
Calling `configure_logging` again replaces the previous setup;
`shutdown_logging` drains the queue and closes the files.
"""

import atexit
import contextlib
import json
import logging
import queue
import sys
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
from pathlib import Path
from typing import Any

from agora.config import Settings
from agora.observability.context import current_log_context
from agora.observability.redaction import redact, redact_text, set_log_content

__all__ = [
  'ConsoleFormatter',
  'DroppingQueueHandler',
  'JsonFormatter',
  'LoggingRuntime',
  'configure_logging',
  'shutdown_logging',
]

LOG_FILE_NAME = 'agora.log'
# Attributes every `LogRecord` has, plus the ones this module adds:
# anything else on a record came from `extra=` and is written as a field.
_RECORD_ATTRS = frozenset(
  vars(logging.LogRecord('', 0, '', 0, '', None, None))
) | {'message', 'asctime', 'taskName', 'correlation', 'event', 'exc_type_name'}
_SENTINEL_TIMEOUT_SECONDS = 5.0


def _extras(record: logging.LogRecord) -> dict[str, Any]:
  fields = {k: v for k, v in vars(record).items() if k not in _RECORD_ATTRS}
  cleaned = redact(fields)
  assert isinstance(cleaned, dict)
  return cleaned


def _correlation(record: logging.LogRecord) -> dict[str, str]:
  bound = getattr(record, 'correlation', None)
  return dict(bound) if bound is not None else current_log_context()


class JsonFormatter(logging.Formatter):
  """One JSON object per line: `ts` (ISO UTC), `level`, `logger`,
  `message`, `event`, the bound correlation ids and the `extra` fields,
  plus `exc_type` / `exc` for an exception."""

  def format(self, record: logging.LogRecord) -> str:
    data: dict[str, Any] = {
      'ts': datetime.fromtimestamp(record.created, UTC).isoformat(
        timespec='milliseconds'
      ),
      'level': record.levelname,
      'logger': record.name,
      'message': redact_text(record.getMessage()),
    }
    event = getattr(record, 'event', None)
    if event is not None:
      data['event'] = str(event)
    for key, value in _correlation(record).items():
      data.setdefault(key, value)
    for key, value in _extras(record).items():
      data.setdefault(key, value)
    exc_type = getattr(record, 'exc_type_name', None)
    exc_text = record.exc_text
    if record.exc_info and record.exc_info[0] is not None:
      exc_type = record.exc_info[0].__name__
      exc_text = self.formatException(record.exc_info)
    if exc_type is not None:
      data['exc_type'] = exc_type
    if exc_text:
      data['exc'] = redact_text(exc_text)
    return json.dumps(data, ensure_ascii=False, default=str)


class ConsoleFormatter(logging.Formatter):
  """Human-readable line for local development, ids appended."""

  def __init__(self) -> None:
    super().__init__('%(asctime)s %(levelname)-7s %(name)s: %(message)s')

  def format(self, record: logging.LogRecord) -> str:
    line = redact_text(super().format(record))
    tags = [f'{k}={v}' for k, v in _correlation(record).items()]
    event = getattr(record, 'event', None)
    if event is not None:
      tags.insert(0, f'event={event}')
    return f'{line} [{" ".join(tags)}]' if tags else line


class _Counter:
  def __init__(self) -> None:
    self._lock = threading.Lock()
    self.value = 0

  def add(self) -> None:
    with self._lock:
      self.value += 1


class DroppingQueueHandler(QueueHandler):
  """Never waits: a full queue drops the record and counts it."""

  def __init__(self, log_queue: queue.Queue[logging.LogRecord | None]) -> None:
    super().__init__(log_queue)
    self._dropped = _Counter()
    self._errors = _Counter()

  @property
  def dropped(self) -> int:
    return self._dropped.value

  @property
  def errors(self) -> int:
    return self._errors.value

  def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
    """Copy what depends on the calling thread before it is queued."""
    copy = logging.makeLogRecord(vars(record))
    copy.message = record.getMessage()
    copy.msg = copy.message
    copy.args = None
    if record.exc_info and record.exc_info[0] is not None:
      copy.exc_text = logging.Formatter().formatException(record.exc_info)
      copy.exc_type_name = record.exc_info[0].__name__
    copy.exc_info = None
    copy.correlation = _correlation(record)
    return copy

  def enqueue(self, record: logging.LogRecord) -> None:
    try:
      self.queue.put_nowait(record)
    except queue.Full:
      self._dropped.add()

  def handleError(self, record: logging.LogRecord) -> None:
    self._errors.add()


class _QuietStreamHandler(logging.StreamHandler):  # type: ignore[type-arg]
  def handleError(self, record: logging.LogRecord) -> None:
    pass  # Never print or raise from the listener thread.


class _QuietRotatingFileHandler(RotatingFileHandler):
  def handleError(self, record: logging.LogRecord) -> None:
    pass


class _Listener(QueueListener):
  def __init__(
    self,
    log_queue: queue.Queue[logging.LogRecord | None],
    *handlers: logging.Handler,
  ) -> None:
    super().__init__(log_queue, *handlers)
    self._bounded = log_queue

  def enqueue_sentinel(self) -> None:
    # The sentinel is `None`; the listener keeps draining, so a full
    # queue frees up quickly.
    self._bounded.put(None, timeout=_SENTINEL_TIMEOUT_SECONDS)


@dataclass
class LoggingRuntime:
  queue_handler: DroppingQueueHandler
  listener: QueueListener
  handlers: list[logging.Handler] = field(default_factory=list)
  log_file: Path | None = None

  @property
  def dropped(self) -> int:
    return self.queue_handler.dropped


_lock = threading.Lock()
_runtime: LoggingRuntime | None = None
_atexit_registered = False


def configure_logging(settings: Settings) -> LoggingRuntime:
  """Install (or replace) the process logging setup; see the module."""
  global _runtime, _atexit_registered
  file_error: OSError | None = None
  with _lock:
    _stop_locked()
    set_log_content(settings.log_content)
    console = _QuietStreamHandler(sys.stderr)
    console.setFormatter(
      JsonFormatter() if settings.log_json_console else ConsoleFormatter()
    )
    handlers: list[logging.Handler] = [console]
    log_file: Path | None = None
    try:
      directory = settings.resolved_log_dir
      directory.mkdir(parents=True, exist_ok=True)
      log_file = directory / LOG_FILE_NAME
      file_handler = _QuietRotatingFileHandler(
        log_file,
        maxBytes=settings.log_max_bytes,
        backupCount=settings.log_backup_count,
        encoding='utf-8',
        delay=True,
      )
    except OSError as error:
      file_error = error
      log_file = None
    else:
      file_handler.setFormatter(JsonFormatter())
      handlers.append(file_handler)
    log_queue: queue.Queue[logging.LogRecord | None] = queue.Queue(
      maxsize=settings.log_queue_size
    )
    queue_handler = DroppingQueueHandler(log_queue)
    listener = _Listener(log_queue, *handlers)
    listener.start()
    root = logging.getLogger()
    root.addHandler(queue_handler)
    root.setLevel(settings.log_level)
    _runtime = LoggingRuntime(queue_handler, listener, handlers, log_file)
    if not _atexit_registered:
      atexit.register(shutdown_logging)
      _atexit_registered = True
    runtime = _runtime
  if file_error is not None:
    logging.getLogger(__name__).warning(
      'File logging disabled; logging to the console only',
      extra={
        'event': 'logging.file_unavailable',
        'error_type': type(file_error).__name__,
      },
    )
  return runtime


def shutdown_logging() -> None:
  """Drain the queue, report dropped records and close the handlers."""
  with _lock:
    _stop_locked()


def _stop_locked() -> None:
  global _runtime
  runtime = _runtime
  if runtime is None:
    return
  _runtime = None
  logging.getLogger().removeHandler(runtime.queue_handler)
  # Shutting down must never fail.
  with contextlib.suppress(Exception):
    runtime.listener.stop()
  if runtime.dropped:
    record = logging.makeLogRecord(
      {
        'name': __name__,
        'levelno': logging.WARNING,
        'levelname': 'WARNING',
        'msg': 'Log records dropped because the queue was full',
        'event': 'logging.records_dropped',
        'dropped': runtime.dropped,
      }
    )
    for handler in runtime.handlers:
      handler.handle(record)
  for handler in runtime.handlers:
    with contextlib.suppress(Exception):
      handler.close()
