import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite
import pytest

from agora.debate.models import Debate, DebateStatus, default_title
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.migrations import MIGRATIONS
from tests.persistence.conftest import DEFAULT_PARTIES, seed_parties

TITLE_MIGRATION = 24


@pytest.fixture(autouse=True)
def madrid_time(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
  """Run under a fixed local zone: titles use the machine's local time."""
  monkeypatch.setenv('TZ', 'Europe/Madrid')
  time.tzset()
  yield
  monkeypatch.undo()
  time.tzset()


def test_default_title_is_the_local_creation_date() -> None:
  created = datetime(2026, 11, 25, 20, 15, 59, 999999, tzinfo=UTC)

  assert default_title(created) == 'Debate 25/11/2026 21:15'
  debate = Debate(id='d', topic='T', party_ids=('a', 'b'), created_at=created)
  assert debate.title == 'Debate 25/11/2026 21:15'


async def test_title_migration_derives_titles_of_existing_rows(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    for version, sql in enumerate(MIGRATIONS[: TITLE_MIGRATION - 1], 1):
      await conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    await conn.execute(
      'INSERT INTO debates (id, topic, config, status, created_at)'
      " VALUES ('old', 'Vivienda', '{}', 'stopped',"
      " '2026-06-01T09:05:30.123456+00:00')"
    )
    await conn.commit()

    await apply_migrations(conn)
    async with conn.execute('SELECT title FROM debates') as cursor:
      rows = await cursor.fetchall()
  finally:
    await conn.close()

  assert [tuple(r) for r in rows] == [('Debate 01/06/2026 11:05',)]


async def test_new_debates_store_their_title(
  conn: aiosqlite.Connection,
) -> None:
  await seed_parties(conn, *DEFAULT_PARTIES)
  repository = SqliteDebateRepository(conn)
  created = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
  await repository.add(
    Debate(id='d', topic='T', party_ids=('pfn', 'ufs'), created_at=created)
  )

  debate = await repository.get('d')

  assert debate is not None
  assert debate.title == 'Debate 02/01/2026 04:04'


async def _owned_rows(conn: aiosqlite.Connection, debate_id: str) -> int:
  """Rows of every table with a `debate_id` column that belong to it."""
  async with conn.execute(
    "SELECT name FROM sqlite_master WHERE type = 'table'"
  ) as cursor:
    tables = [row[0] for row in await cursor.fetchall()]
  total = 0
  for table in tables:
    async with conn.execute(f'PRAGMA table_info({table})') as cursor:
      columns = {row[1] for row in await cursor.fetchall()}
    if 'debate_id' in columns:
      async with conn.execute(
        f'SELECT COUNT(*) FROM {table} WHERE debate_id = ?', (debate_id,)
      ) as cursor:
        row = await cursor.fetchone()
      assert row is not None
      total += int(row[0])
  return total


async def test_delete_removes_every_owned_row_and_nothing_else(
  conn: aiosqlite.Connection,
) -> None:
  await seed_parties(conn, *DEFAULT_PARTIES)
  repository = SqliteDebateRepository(conn)
  for debate_id in ('gone', 'kept'):
    await repository.add(
      Debate(
        id=debate_id,
        topic='T',
        party_ids=('pfn', 'ufs'),
        status=DebateStatus.STOPPED,
      )
    )
  script = """
    INSERT INTO rounds VALUES ('{d}', 1, 'completed', '2026-01-01', NULL);
    INSERT INTO interventions (id, debate_id, round_number, sequence,
      speaker_id, kind, content, addressed_to, citations, created_at)
      VALUES ('{d}-m', '{d}', 1, 1, 'moderator', 'moderator', '¿?',
      '["pfn"]', '[]', '2026-01-01');
    INSERT INTO interventions (id, debate_id, round_number, sequence,
      speaker_id, kind, content, addressed_to, citations, created_at)
      VALUES ('{d}-i', '{d}', 1, 2, 'pfn', 'reply', 'Sí', '[]', '[]',
      '2026-01-01');
    INSERT INTO intervention_citations (intervention_id, position,
      document_id, chunk_id, filename, page, section, excerpt)
      VALUES ('{d}-i', 0, 'doc', 'c1',
      'a.txt', NULL, NULL, 'x');
    INSERT INTO directed_questions (debate_id, moderator_intervention_id,
      target_party, status, response_intervention_id, created_at)
      VALUES ('{d}', '{d}-m', 'pfn', 'answered', '{d}-i', '2026-01-01');
    INSERT INTO claims (id, debate_id, round_number, position,
      intervention_id, speaker_id, kind, quote, text)
      VALUES ('{d}-c', '{d}', 1, 0, '{d}-i', 'pfn', 'fact', 'q', 't');
    INSERT INTO claim_evidence (claim_id, position, marker, document_id,
      chunk_id, filename, excerpt, relation)
      VALUES ('{d}-c', 0, 'E1', 'doc', 'c1', 'a.txt', 'x', 'supports');
    INSERT INTO cost_records (debate_id, agent_id, round_number, purpose,
      model, prompt_tokens, completion_tokens, cost_eur, estimated,
      pricing_source, created_at, call_id)
      VALUES ('{d}', 'pfn', 1, 'intervention', 'm', 1, 1, '0.1', 0, 'x',
      '2026-01-01', '{d}-call');
    INSERT INTO debate_trace_events (debate_id, ts, kind, created_at)
      VALUES ('{d}', '2026-01-01', 'x', '2026-01-01');
    INSERT INTO debate_event_sequences VALUES ('{d}', 7);
  """
  await conn.execute(
    'INSERT INTO documents (id, filename, source_type, format,'
    " content_hash, status, ingested_at, updated_at) VALUES ('doc',"
    " 'a.txt', 'manual', 'txt', 'h', 'indexed', '2026', '2026')"
  )
  for debate_id in ('gone', 'kept'):
    await conn.executescript(script.format(d=debate_id))
  await conn.commit()
  kept_before = await _owned_rows(conn, 'kept')

  assert await repository.delete('gone', statuses={DebateStatus.STOPPED})

  assert await repository.get('gone') is None
  assert await _owned_rows(conn, 'gone') == 0
  async with conn.execute(
    'SELECT COUNT(*) FROM intervention_citations WHERE intervention_id LIKE'
    " 'gone%'"
  ) as cursor:
    assert tuple(await cursor.fetchone() or ()) == (0,)
  assert await _owned_rows(conn, 'kept') == kept_before
  assert await repository.get('kept') is not None
  async with conn.execute('SELECT COUNT(*) FROM documents') as cursor:
    assert tuple(await cursor.fetchone() or ()) == (1,)
  async with conn.execute('SELECT COUNT(*) FROM parties') as cursor:
    assert tuple(await cursor.fetchone() or ()) == (len(DEFAULT_PARTIES),)


async def test_delete_refuses_a_status_outside_the_allowed_ones(
  conn: aiosqlite.Connection,
) -> None:
  await seed_parties(conn, *DEFAULT_PARTIES)
  repository = SqliteDebateRepository(conn)
  await repository.add(
    Debate(
      id='d',
      topic='T',
      party_ids=('pfn', 'ufs'),
      status=DebateStatus.RUNNING,
    )
  )

  assert not await repository.delete('d', statuses={DebateStatus.STOPPED})
  assert await repository.get('d') is not None
