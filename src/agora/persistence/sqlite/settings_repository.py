"""Application setting overrides (`app_settings`, migration 26).

Holds only explicit overrides of whitelisted settings (see
`agora.settings_store`), one JSON value per key. Each write commits.
"""

import json
from typing import Any

import aiosqlite

from agora.shared.types import utc_now


class SqliteSettingsRepository:
  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def load(self) -> dict[str, Any]:
    """Every stored override, key -> decoded JSON value."""
    async with self._conn.execute(
      'SELECT key, value FROM app_settings ORDER BY key'
    ) as cursor:
      rows = await cursor.fetchall()
    return {str(row[0]): json.loads(row[1]) for row in rows}

  async def save(self, values: dict[str, Any]) -> None:
    """Insert or replace these overrides in one transaction."""
    now = utc_now().isoformat()
    try:
      await self._conn.executemany(
        'INSERT INTO app_settings (key, value, updated_at)'
        ' VALUES (?, ?, ?)'
        ' ON CONFLICT (key) DO UPDATE'
        ' SET value = excluded.value, updated_at = excluded.updated_at',
        [(key, json.dumps(value), now) for key, value in values.items()],
      )
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()

  async def delete(self, key: str) -> None:
    try:
      await self._conn.execute('DELETE FROM app_settings WHERE key = ?', (key,))
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()
