import json
import logging
import queue
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agora.config import Settings
from agora.observability import (
  REDACTED,
  DroppingQueueHandler,
  JsonFormatter,
  bind_log_context,
  configure_logging,
  content_summary,
  current_log_context,
  redact,
  shutdown_logging,
)


@pytest.fixture(autouse=True)
def _restore_root_logger() -> Iterator[None]:
  root = logging.getLogger()
  level = root.level
  yield
  shutdown_logging()
  root.setLevel(level)


def make_record(
  msg: str,
  *args: object,
  extra: dict[str, Any] | None = None,
  level: int = logging.INFO,
) -> logging.LogRecord:
  return logging.getLogger('agora.test').makeRecord(
    'agora.test', level, __file__, 1, msg, args, None, extra=extra
  )


def settings_for(tmp_path: Path, **overrides: Any) -> Settings:
  return Settings(_env_file=None, data_dir=tmp_path, **overrides)


def read_lines(path: Path) -> list[dict[str, Any]]:
  return [json.loads(line) for line in path.read_text().splitlines()]


def test_json_formatter_emits_one_object_per_record() -> None:
  record = make_record(
    'turno %s', 3, extra={'event': 'speaker_selected', 'reason': 'balance'}
  )

  line = JsonFormatter().format(record)

  data = json.loads(line)
  assert '\n' not in line
  assert data['message'] == 'turno 3'
  assert data['level'] == 'INFO'
  assert data['logger'] == 'agora.test'
  assert data['event'] == 'speaker_selected'
  assert data['reason'] == 'balance'
  assert data['ts'].endswith('+00:00')


def test_json_formatter_includes_exception_type() -> None:
  try:
    raise ValueError('boom')
  except ValueError:
    record = logging.getLogger('agora.test').makeRecord(
      'agora.test',
      logging.ERROR,
      __file__,
      1,
      'falló',
      (),
      __import__('sys').exc_info(),
    )

  data = json.loads(JsonFormatter().format(record))

  assert data['exc_type'] == 'ValueError'
  assert 'Traceback' in data['exc']


def test_bound_correlation_ids_are_injected_and_restored() -> None:
  with bind_log_context(debate_id='d1'):
    with bind_log_context(agent_id='psoe', round_id='2'):
      inner = json.loads(JsonFormatter().format(make_record('x')))
    outer = current_log_context()

  assert inner['debate_id'] == 'd1'
  assert inner['agent_id'] == 'psoe'
  assert inner['round_id'] == '2'
  assert outer == {'debate_id': 'd1'}
  assert current_log_context() == {}


def test_unknown_correlation_key_is_rejected() -> None:
  with pytest.raises(ValueError), bind_log_context(user='x'):
    pass  # pragma: no cover


def test_redact_hides_secret_keys_and_values_recursively() -> None:
  data = {
    'api_key': 'abc',
    'nested': {'Authorization': 'Bearer abc.def', 'ok': 1},
    'items': [{'password': 'p'}, 'token sk-abcdefghijklmnopqrstuvwx'],
    'refresh_token': 'r',
    'prompt_tokens': 12,
    'max_tokens': 60,
    'note': 'clave AIzaSyA1234567890abcdefghijklmnop',
  }

  clean = redact(data)

  assert clean['api_key'] == REDACTED
  assert clean['nested'] == {'Authorization': REDACTED, 'ok': 1}
  assert clean['items'][0] == {'password': REDACTED}
  assert 'sk-' not in clean['items'][1]
  assert clean['refresh_token'] == REDACTED
  assert clean['prompt_tokens'] == 12
  assert clean['max_tokens'] == 60
  assert 'AIza' not in clean['note']
  assert data['api_key'] == 'abc'  # The input is left untouched.


def test_formatter_redacts_message_and_extra_fields() -> None:
  record = make_record(
    'auth Bearer secreto123 key sk-abcdefghijklmnopqrstuvwx',
    extra={'headers': {'x-api-key': 'k'}},
  )

  line = JsonFormatter().format(record)

  assert 'secreto123' not in line
  assert 'sk-abcdef' not in line
  assert json.loads(line)['headers'] == {'x-api-key': REDACTED}


def test_content_summary_hides_text_unless_enabled() -> None:
  text = 'Pasaje documental ' * 100

  hidden = content_summary(text)
  shown = content_summary(text, log_content=True, limit=50)

  assert hidden['chars'] == len(text)
  assert len(hidden['sha256']) == 12
  assert 'preview' not in hidden
  assert shown['preview'].startswith('Pasaje documental')
  assert len(shown['preview']) <= 51  # 50 chars plus the ellipsis


def test_full_queue_drops_records_without_blocking() -> None:
  handler = DroppingQueueHandler(queue.Queue(maxsize=2))
  logger = logging.getLogger('agora.test.drop')
  logger.propagate = False
  logger.addHandler(handler)
  try:
    started = time.monotonic()
    for i in range(5):
      logger.warning('línea %d', i)
    elapsed = time.monotonic() - started
  finally:
    logger.removeHandler(handler)
    logger.propagate = True

  assert handler.dropped == 3
  assert elapsed < 1.0


class _BrokenQueue(queue.Queue[logging.LogRecord | None]):
  def put_nowait(self, item: logging.LogRecord | None) -> None:
    raise RuntimeError('queue broken')


def test_handler_failure_never_raises_nor_prints(
  capsys: pytest.CaptureFixture[str],
) -> None:
  handler = DroppingQueueHandler(_BrokenQueue())
  logger = logging.getLogger('agora.test.broken')
  logger.propagate = False
  logger.addHandler(handler)
  try:
    logger.error('esto no debe romper nada')
  finally:
    logger.removeHandler(handler)
    logger.propagate = True

  assert handler.errors == 1
  assert capsys.readouterr().err == ''


def test_pipeline_writes_json_lines_with_context(tmp_path: Path) -> None:
  runtime = configure_logging(settings_for(tmp_path))
  with bind_log_context(debate_id='d9', request_id='r1'):
    logging.getLogger('agora.test').info(
      'hola', extra={'event': 'test.event', 'api_key': 'oculta'}
    )
  shutdown_logging()

  assert runtime.log_file == tmp_path / 'logs' / 'agora.log'
  lines = [
    line
    for line in read_lines(runtime.log_file)
    if line['logger'] == 'agora.test'
  ]
  assert lines == [
    {
      'ts': lines[0]['ts'],
      'level': 'INFO',
      'logger': 'agora.test',
      'message': 'hola',
      'event': 'test.event',
      'debate_id': 'd9',
      'request_id': 'r1',
      'api_key': REDACTED,
    }
  ]


def test_rotation_keeps_the_configured_backups(tmp_path: Path) -> None:
  runtime = configure_logging(
    settings_for(tmp_path, log_max_bytes=1024, log_backup_count=2)
  )
  logger = logging.getLogger('agora.test')
  for i in range(300):
    logger.info('línea de relleno número %d', i)
  shutdown_logging()

  assert runtime.log_file is not None
  log_dir = runtime.log_file.parent
  assert (log_dir / 'agora.log.1').exists()
  assert (log_dir / 'agora.log.2').exists()
  assert not (log_dir / 'agora.log.3').exists()


def test_configure_is_idempotent(tmp_path: Path) -> None:
  configure_logging(settings_for(tmp_path))
  runtime = configure_logging(settings_for(tmp_path, log_level='DEBUG'))

  root = logging.getLogger()
  ours = [h for h in root.handlers if isinstance(h, DroppingQueueHandler)]
  assert ours == [runtime.queue_handler]
  assert root.level == logging.DEBUG


def test_unusable_log_dir_falls_back_to_console(tmp_path: Path) -> None:
  blocker = tmp_path / 'not-a-dir'
  blocker.write_text('x')

  runtime = configure_logging(settings_for(tmp_path, log_dir=blocker / 'x'))
  logging.getLogger('agora.test').info('sigue funcionando')
  shutdown_logging()

  assert runtime.log_file is None
