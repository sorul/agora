"""SQLite implementation of the `EventSequenceStore` port.

Give it a connection of its own: it commits after every reservation, which
must not commit or roll back another component's half-done work.
"""

import asyncio

import aiosqlite


class SqliteEventSequenceStore:
  """Per-debate high water of reserved event `seq` values."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn
    self._lock = asyncio.Lock()

  async def high_water(self, debate_id: str) -> int:
    async with self._conn.execute(
      'SELECT high_water FROM debate_event_sequences WHERE debate_id = ?',
      (debate_id,),
    ) as cursor:
      row = await cursor.fetchone()
    return 0 if row is None else int(row[0])

  async def reserve(self, debate_id: str, count: int) -> int:
    async with self._lock:
      try:
        async with self._conn.execute(
          'INSERT INTO debate_event_sequences (debate_id, high_water)'
          ' VALUES (?, ?) ON CONFLICT (debate_id)'
          ' DO UPDATE SET high_water = high_water + excluded.high_water'
          ' RETURNING high_water',
          (debate_id, count),
        ) as cursor:
          row = await cursor.fetchone()
      except BaseException:
        await self._conn.rollback()
        raise
      await self._conn.commit()
    assert row is not None
    return int(row[0])
