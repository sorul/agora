"""SQLite connection setup and migration runner."""

from pathlib import Path

import aiosqlite

from agora.persistence.sqlite.migrations import MIGRATIONS


async def open_database(path: Path) -> aiosqlite.Connection:
  """Open a connection with foreign keys enforced and WAL journaling."""
  path.parent.mkdir(parents=True, exist_ok=True)
  conn = await aiosqlite.connect(path)
  await conn.execute('PRAGMA foreign_keys = ON')
  # The journal_mode pragma returns a row; consume and close its cursor so
  # no statement stays in progress (which would block a later COMMIT).
  async with conn.execute('PRAGMA journal_mode = WAL') as cursor:
    await cursor.fetchall()
  return conn


async def apply_migrations(conn: aiosqlite.Connection) -> None:
  """Apply pending migrations atomically, tracked by `user_version`."""
  async with conn.execute('PRAGMA user_version') as cursor:
    row = await cursor.fetchone()
  current = int(row[0]) if row else 0
  for version, sql in enumerate(MIGRATIONS[current:], start=current + 1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
