"""Migration 17: the `directed_questions` table and its backfill from the
directed moderator messages stored before it."""

import json
import sqlite3
from pathlib import Path

import aiosqlite
import pytest

from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.migrations import MIGRATIONS

A, B = 'pa', 'pb'


async def v16(path: Path) -> aiosqlite.Connection:
  conn = await open_database(path)
  for version, sql in enumerate(MIGRATIONS[:16], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  return conn


async def add_debate(
  conn: aiosqlite.Connection, debate_id: str, status: str
) -> None:
  await conn.execute(
    'INSERT INTO debates (id, topic, config, status, created_at)'
    " VALUES (?, 'Tema', '{}', ?, '2026-06-01T10:00:00+00:00')",
    (debate_id, status),
  )
  await conn.executemany(
    'INSERT INTO debate_participants (debate_id, party_id, position)'
    ' VALUES (?, ?, ?)',
    [(debate_id, A, 0), (debate_id, B, 1)],
  )


async def add_row(
  conn: aiosqlite.Connection,
  debate_id: str,
  sequence: int,
  speaker: str,
  *,
  kind: str = 'reply',
  to: tuple[str, ...] = (),
) -> str:
  row_id = f'{debate_id}-{sequence}'
  await conn.execute(
    'INSERT INTO interventions (id, debate_id, round_number, sequence,'
    ' speaker_id, kind, content, addressed_to, citations, created_at,'
    ' message_kind) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)',
    (
      row_id,
      debate_id,
      sequence,
      speaker,
      kind,
      'Texto',
      json.dumps(list(to)),
      '[]',
      f'2026-06-01T10:00:{sequence:02d}+00:00',
      'question' if kind == 'moderator' else None,
    ),
  )
  return row_id


async def test_v17_backfills_directed_messages(tmp_path: Path) -> None:
  conn = await v16(tmp_path / 'agora.db')
  try:
    await add_debate(conn, 'live', 'paused')
    answered = await add_row(
      conn, 'live', 1, 'moderator', kind='moderator', to=(A,)
    )
    await add_row(conn, 'live', 2, B)
    response = await add_row(conn, 'live', 3, A)
    pending = await add_row(
      conn, 'live', 4, 'moderator', kind='moderator', to=(B,)
    )
    await add_row(conn, 'live', 5, 'moderator', kind='moderator')
    await add_row(conn, 'live', 6, 'moderator', kind='topic_change')
    await add_row(conn, 'live', 7, 'moderator', kind='moderator', to=('x',))
    await add_row(conn, 'live', 8, A)
    terminal: dict[str, str] = {}
    for debate_id, status in (
      ('fin', 'finished'),
      ('stop', 'stopped'),
      ('fail', 'failed'),
    ):
      await add_debate(conn, debate_id, status)
      await add_row(conn, debate_id, 1, A)
      terminal[status] = await add_row(
        conn, debate_id, 2, 'moderator', kind='moderator', to=(A,)
      )
    await conn.commit()

    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    async with conn.execute(
      'SELECT moderator_intervention_id, debate_id, target_party, status,'
      ' response_intervention_id, reason, created_at, resolved_at'
      ' FROM directed_questions ORDER BY id'
    ) as cursor:
      rows = {r[0]: tuple(r[1:]) for r in await cursor.fetchall()}
    with pytest.raises(sqlite3.IntegrityError):
      await conn.execute(
        'INSERT INTO directed_questions (debate_id,'
        ' moderator_intervention_id, target_party, status, created_at)'
        " VALUES ('live', ?, 'pa', 'pending', 't')",
        (answered,),
      )
    with pytest.raises(sqlite3.IntegrityError):
      await conn.execute(
        'UPDATE directed_questions SET status = ? WHERE debate_id = ?',
        ('garbage', 'live'),
      )
    await conn.execute("DELETE FROM debates WHERE id = 'live'")
    async with conn.execute(
      "SELECT COUNT(*) FROM directed_questions WHERE debate_id = 'live'"
    ) as cursor:
      left = await cursor.fetchone()
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert set(rows) == {answered, pending, *terminal.values()}
  assert rows[answered][:5] == ('live', A, 'answered', response, None)
  assert rows[answered][6] == '2026-06-01T10:00:03+00:00'
  assert rows[pending][:5] == ('live', B, 'pending', None, None)
  assert rows[pending][5] == '2026-06-01T10:00:04+00:00'
  assert rows[pending][6] is None
  expected = {
    'finished': ('unanswerable', 'no_turns_left'),
    'stopped': ('cancelled', 'debate_stopped'),
    'failed': ('cancelled', 'debate_failed'),
  }
  for status, (outcome, reason) in expected.items():
    row = rows[terminal[status]]
    assert row[2:5] == (outcome, None, reason)
    assert row[6] is not None
  assert left == (0,)
