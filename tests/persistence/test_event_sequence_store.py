import asyncio
from pathlib import Path

from agora.orchestration.events import EventSequenceStore
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.event_sequence_store import (
  SqliteEventSequenceStore,
)


async def test_reservations_are_durable_and_per_debate(tmp_path: Path) -> None:
  path = tmp_path / 'agora.db'
  conn = await open_database(path)
  await apply_migrations(conn)
  store: EventSequenceStore = SqliteEventSequenceStore(conn)
  try:
    assert await store.high_water('a') == 0
    assert await store.reserve('a', 256) == 256
    assert await store.reserve('a', 256) == 512
    assert await store.reserve('b', 10) == 10
  finally:
    await conn.close()

  reopened = await open_database(path)
  try:
    again = SqliteEventSequenceStore(reopened)
    assert await again.high_water('a') == 512
    assert await again.high_water('b') == 10
    results = await asyncio.gather(*(again.reserve('a', 1) for _ in range(5)))
  finally:
    await reopened.close()

  assert sorted(results) == [513, 514, 515, 516, 517]
