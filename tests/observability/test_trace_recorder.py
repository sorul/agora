import json
import logging
import sqlite3

import pytest

from agora.observability import REDACTED, TraceEvent, TraceRecorder


class MemoryStore:
  def __init__(self) -> None:
    self.events: list[TraceEvent] = []
    self.closed = False

  async def append(self, event: TraceEvent) -> None:
    self.events.append(event)

  async def close(self) -> None:
    self.closed = True


class FailingStore(MemoryStore):
  async def append(self, event: TraceEvent) -> None:
    raise sqlite3.OperationalError('database is locked')


async def test_records_events_with_correlation_fields() -> None:
  store = MemoryStore()

  async def open_store() -> MemoryStore:
    return store

  recorder = TraceRecorder(open_store)
  ok = await recorder.record(
    'd1',
    'speaker_selected',
    round_number=2,
    agent_id='psoe',
    payload={'reason': 'balance'},
  )
  await recorder.close()

  assert ok is True
  [event] = store.events
  assert event.debate_id == 'd1'
  assert event.kind == 'speaker_selected'
  assert event.round_number == 2
  assert event.agent_id == 'psoe'
  assert event.payload == {'reason': 'balance'}
  assert event.ts.tzinfo is not None
  assert store.closed


async def test_store_opens_lazily_once() -> None:
  opened: list[MemoryStore] = []

  async def open_store() -> MemoryStore:
    opened.append(MemoryStore())
    return opened[-1]

  recorder = TraceRecorder(open_store)
  assert opened == []
  await recorder.record('d1', 'budget_paused')
  await recorder.record('d1', 'execution_failed')

  assert len(opened) == 1
  assert [e.kind for e in opened[0].events] == [
    'budget_paused',
    'execution_failed',
  ]


async def test_payload_is_redacted_and_bounded() -> None:
  store = MemoryStore()

  async def open_store() -> MemoryStore:
    return store

  recorder = TraceRecorder(open_store, max_payload_bytes=256)
  await recorder.record('d1', 'retrieval', payload={'api_key': 'k'})
  await recorder.record('d1', 'retrieval', payload={'text': 'x' * 10_000})
  await recorder.record(
    'd1', 'retrieval', payload={f'k{i}': 'v' * 40 for i in range(50)}
  )

  redacted, long_value, too_big = (e.payload for e in store.events)
  assert redacted == {'api_key': REDACTED}
  assert len(json.dumps(long_value)) <= 256
  assert str(long_value['text']).endswith('…')
  assert too_big['truncated'] is True
  assert len(json.dumps(too_big)) <= 256


async def test_write_failure_is_logged_and_never_raises(
  caplog: pytest.LogCaptureFixture,
) -> None:
  async def open_store() -> FailingStore:
    return FailingStore()

  recorder = TraceRecorder(open_store)
  with caplog.at_level(logging.WARNING):
    ok = await recorder.record('d1', 'speaker_selected')

  assert ok is False
  assert recorder.failures == 1
  assert any(
    getattr(r, 'event', None) == 'trace.write_failed' for r in caplog.records
  )


async def test_open_failure_is_retried_later() -> None:
  attempts = 0
  store = MemoryStore()

  async def open_store() -> MemoryStore:
    nonlocal attempts
    attempts += 1
    if attempts == 1:
      raise sqlite3.OperationalError('unable to open database file')
    return store

  recorder = TraceRecorder(open_store)

  assert await recorder.record('d1', 'speaker_selected') is False
  assert await recorder.record('d1', 'speaker_selected') is True
  assert len(store.events) == 1
