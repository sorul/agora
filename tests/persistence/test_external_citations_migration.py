"""Migration 28 keeps v27 rows intact and cascades its new tables."""

import hashlib
from pathlib import Path

import aiosqlite

from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.migrations import MIGRATIONS


async def _dump(
  conn: aiosqlite.Connection, tables: list[str]
) -> dict[str, str]:
  out: dict[str, str] = {}
  for t in tables:
    async with conn.execute(f'SELECT * FROM {t} ORDER BY rowid') as cur:
      out[t] = hashlib.sha256(repr(await cur.fetchall()).encode()).hexdigest()
  return out


async def test_v27_rows_survive_migration_28_and_claim_delete_cascades(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'a.db')
  for version, sql in enumerate(MIGRATIONS[:27], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  async with conn.execute(
    'SELECT name FROM sqlite_master'
    " WHERE type='table' AND name NOT LIKE 'sqlite_%'"
  ) as cur:
    tables = [r[0] for r in await cur.fetchall()]
  before = await _dump(conn, tables)
  await apply_migrations(conn)
  after = await _dump(conn, tables)
  assert before == after
  async with conn.execute(
    'PRAGMA foreign_key_list(claim_external_evidence)'
  ) as cur:
    fks = await cur.fetchall()
  assert {r[2] for r in fks} == {'claims', 'external_sources'}
  assert all(r[6] == 'CASCADE' for r in fks)
  async with conn.execute(
    'PRAGMA foreign_key_list(intervention_external_citations)'
  ) as cur:
    fks = await cur.fetchall()
  assert {r[2] for r in fks} == {'interventions', 'external_sources'}
  assert all(r[6] == 'CASCADE' for r in fks)
  async with conn.execute('PRAGMA foreign_keys') as cur:
    row = await cur.fetchone()
  assert row is not None
  assert row[0] == 1
  await conn.close()
