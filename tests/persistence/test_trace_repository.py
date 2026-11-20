"""Migration 18 and the diagnostic trace repository."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiosqlite

from agora.observability import TraceEvent, TraceRecorder
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.migrations import MIGRATIONS
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository

T0 = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)


async def add_debate(conn: aiosqlite.Connection, debate_id: str) -> None:
  await conn.execute(
    'INSERT INTO debates (id, topic, config, status, created_at)'
    " VALUES (?, 'Tema', '{}', 'running', '2026-11-20T10:00:00+00:00')",
    (debate_id,),
  )
  await conn.commit()


async def table_names(conn: aiosqlite.Connection) -> set[str]:
  async with conn.execute(
    "SELECT name FROM sqlite_master WHERE type = 'table'"
  ) as cursor:
    return {str(row[0]) for row in await cursor.fetchall()}


async def user_version(conn: aiosqlite.Connection) -> int:
  async with conn.execute('PRAGMA user_version') as cursor:
    row = await cursor.fetchone()
  assert row is not None
  return int(row[0])


def event(
  debate_id: str, kind: str, minutes: int, **fields: object
) -> TraceEvent:
  return TraceEvent(
    debate_id=debate_id,
    kind=kind,  # type: ignore[arg-type]
    ts=T0 + timedelta(minutes=minutes),
    **fields,  # type: ignore[arg-type]
  )


async def test_fresh_database_has_the_trace_table(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    assert 'debate_trace_events' in await table_names(conn)
    assert await user_version(conn) == len(MIGRATIONS) >= 18
  finally:
    await conn.close()


async def test_v17_database_upgrades_keeping_its_debates(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    for version, sql in enumerate(MIGRATIONS[:17], start=1):
      await conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    await add_debate(conn, 'old')

    await apply_migrations(conn)

    assert await user_version(conn) == len(MIGRATIONS)
    async with conn.execute('SELECT id FROM debates') as cursor:
      assert [r[0] for r in await cursor.fetchall()] == ['old']
    traces = SqliteTraceRepository(conn)
    assert await traces.list_for_debate('old') == []
  finally:
    await conn.close()


async def test_trace_reconstruction_is_ordered_per_debate(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    await add_debate(conn, 'd1')
    await add_debate(conn, 'd2')
    traces = SqliteTraceRepository(conn)
    # Stored in recording order even when timestamps are out of order.
    await traces.append(
      event(
        'd1',
        'speaker_selected',
        5,
        round_number=1,
        agent_id='psoe',
        payload={'reason': 'opening'},
      )
    )
    await traces.append(event('d2', 'speaker_selected', 1))
    await traces.append(
      event('d1', 'budget_paused', 2, payload={'reason': 'budget_exhausted'})
    )
    await traces.append(
      event('d1', 'execution_failed', 3, intervention_id='i-1')
    )

    stored = await traces.list_for_debate('d1')

    assert [e.kind for e in stored] == [
      'speaker_selected',
      'budget_paused',
      'execution_failed',
    ]
    ids = [e.id or 0 for e in stored]
    assert ids == sorted(ids)
    first = stored[0]
    assert first.round_number == 1
    assert first.agent_id == 'psoe'
    assert first.payload == {'reason': 'opening'}
    assert first.ts == T0 + timedelta(minutes=5)
    assert stored[2].intervention_id == 'i-1'
  finally:
    await conn.close()


async def test_recorder_writes_on_its_own_connection(tmp_path: Path) -> None:
  path = tmp_path / 'agora.db'
  conn = await open_database(path)
  try:
    await apply_migrations(conn)
    await add_debate(conn, 'd1')
    recorder = TraceRecorder(
      lambda: SqliteTraceRepository.open(lambda: open_database(path))
    )
    assert await recorder.record('d1', 'speaker_selected', agent_id='pp')
    await recorder.close()

    stored = await SqliteTraceRepository(conn).list_for_debate('d1')
    assert [(e.kind, e.agent_id) for e in stored] == [
      ('speaker_selected', 'pp')
    ]
  finally:
    await conn.close()


async def test_coordinator_decisions_are_listed_from_the_trace(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    await add_debate(conn, 'd1')
    await add_debate(conn, 'd2')
    traces = SqliteTraceRepository(conn)
    decision = {'reason': 'balance_llm', 'llm_used': True, 'note': 'Réplica.'}
    await traces.append(event('d1', 'speaker_selected', 1, payload=decision))
    await traces.append(event('d1', 'challenge', 2))
    await traces.append(event('d2', 'speaker_selected', 3))
    await traces.append(event('d1', 'speaker_selected', 4, agent_id='pp'))

    listed = await traces.list_coordinator_decisions('d1')

    assert [(e.kind, e.agent_id) for e in listed] == [
      ('speaker_selected', None),
      ('speaker_selected', 'pp'),
    ]
    assert listed[0].payload == decision
  finally:
    await conn.close()
