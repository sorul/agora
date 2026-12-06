"""Terminal debates never keep an actionable challenge (brief §11).

The terminal status change expires the pending challenges in its own
transaction with a preserved reason; answered, expired and dropped rows
never change; migration 30 closes those older versions left pending.
"""

from pathlib import Path

import aiosqlite
import pytest

from agora.debate.challenges import Challenge, ChallengeStatus
from agora.debate.errors import InvalidStatusTransitionError
from agora.debate.models import DebateStatus
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
)
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.migrations import MIGRATIONS
from agora.persistence.sqlite.transaction import transaction
from tests.persistence.test_challenge_repository import add_turn, make
from tests.persistence.test_trace_repository import add_debate

REPAIR_MIGRATION = 30


async def add_round(conn: aiosqlite.Connection, number: int) -> None:
  await conn.execute(
    'INSERT INTO rounds (debate_id, number, status, started_at)'
    " VALUES ('d1', ?, 'completed', '2026-11-20T10:00:00+00:00')",
    (number,),
  )
  await conn.commit()


@pytest.fixture
async def seeded(conn: aiosqlite.Connection) -> SqliteChallengeRepository:
  await add_debate(conn, 'd1')
  await add_turn(conn, 'd1', 't1', 1)
  await add_turn(conn, 'd1', 't2', 2)
  await add_round(conn, 1)
  await add_round(conn, 2)
  return SqliteChallengeRepository(conn)


async def answered_and_pending(
  conn: aiosqlite.Connection, repo: SqliteChallengeRepository
) -> tuple[Challenge, Challenge]:
  async with transaction(conn):
    answered = await repo.insert(make())
    pending = await repo.insert(make('cc', 'bb', kind='question'))
  assert answered.id is not None
  async with transaction(conn):
    await repo.resolve([answered.id], 't2', debate_id='d1', round_number=2)
  [answered] = [
    c for c in await repo.list_for_debate('d1') if c.id == answered.id
  ]
  return answered, pending


@pytest.mark.parametrize(
  ('status', 'reason'),
  [
    (DebateStatus.STOPPED, 'debate_stopped'),
    (DebateStatus.FINISHED, 'debate_finished'),
    (DebateStatus.FAILED, 'debate_failed'),
  ],
)
async def test_terminal_status_expires_pending_challenges(
  conn: aiosqlite.Connection,
  seeded: SqliteChallengeRepository,
  status: DebateStatus,
  reason: str,
) -> None:
  answered, pending = await answered_and_pending(conn, seeded)

  await SqliteDebateRepository(conn).update_status('d1', status)

  rows = {c.id: c for c in await seeded.list_for_debate('d1')}
  closed = rows[pending.id]
  assert closed.status is ChallengeStatus.EXPIRED
  assert closed.reason == reason
  assert closed.resolved_round == 2
  assert closed.resolved_at is not None
  assert closed.resolved_by_intervention_id is None
  # History is preserved: the answered challenge is unchanged.
  assert rows[answered.id] == answered
  assert await seeded.pending('d1') == []


async def test_closing_is_idempotent(
  conn: aiosqlite.Connection, seeded: SqliteChallengeRepository
) -> None:
  await answered_and_pending(conn, seeded)
  debates = SqliteDebateRepository(conn)
  await debates.update_status('d1', DebateStatus.STOPPED)
  before = await seeded.list_for_debate('d1')

  with pytest.raises(InvalidStatusTransitionError):
    await debates.update_status('d1', DebateStatus.STOPPED)

  assert await seeded.list_for_debate('d1') == before


async def test_a_refused_terminal_write_closes_nothing(
  conn: aiosqlite.Connection, seeded: SqliteChallengeRepository
) -> None:
  _, pending = await answered_and_pending(conn, seeded)
  debates = SqliteDebateRepository(conn)
  await debates.update_status('d1', DebateStatus.PAUSED)
  await debates.update_status('d1', DebateStatus.RUNNING)

  # `paused` and `running` leave pending challenges untouched.
  assert [c.id for c in await seeded.pending('d1')] == [pending.id]


async def _v29_with_challenges(path: Path) -> aiosqlite.Connection:
  conn = await open_database(path)
  for version, sql in enumerate(MIGRATIONS[:29], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  for debate_id, status in (
    ('stopped', 'stopped'),
    ('failed', 'failed'),
    ('live', 'paused'),
  ):
    await conn.execute(
      'INSERT INTO debates (id, topic, config, status, created_at)'
      " VALUES (?, 'Tema', '{}', ?, '2026-11-20T10:00:00+00:00')",
      (debate_id, status),
    )
    await conn.execute(
      'INSERT INTO interventions (id, debate_id, round_number, sequence,'
      ' speaker_id, kind, content, addressed_to, citations, created_at)'
      " VALUES (?, ?, 1, 1, 'aa', 'reply', 'Texto', '[]', '[]',"
      " '2026-11-20T10:00:00+00:00')",
      (f'{debate_id}-t1', debate_id),
    )
    await conn.execute(
      'INSERT INTO rounds (debate_id, number, status, started_at)'
      " VALUES (?, 3, 'completed', '2026-11-20T10:00:00+00:00')",
      (debate_id,),
    )
    for status_value, reason in (
      ('pending', None),
      ('answered', None),
      ('expired', 'no_reply'),
      ('dropped', 'topic_changed'),
    ):
      await conn.execute(
        'INSERT INTO challenges (debate_id, source_intervention_id,'
        ' source_agent_id, target_agent_id, kind, status, round_number,'
        ' reason, created_at)'
        " VALUES (?, ?, 'aa', 'bb', 'challenge', ?, 1, ?,"
        " '2026-11-20T10:00:00+00:00')",
        (debate_id, f'{debate_id}-t1', status_value, reason),
      )
  await conn.commit()
  return conn


async def _rows(conn: aiosqlite.Connection) -> list[tuple[object, ...]]:
  async with conn.execute(
    'SELECT debate_id, status, reason, resolved_round, resolved_at'
    ' FROM challenges ORDER BY id'
  ) as cursor:
    return [tuple(row) for row in await cursor.fetchall()]


async def test_migration_closes_pending_challenges_of_terminal_debates(
  tmp_path: Path,
) -> None:
  conn = await _v29_with_challenges(tmp_path / 'agora.db')
  try:
    before = await _rows(conn)
    await apply_migrations(conn)
    after = await _rows(conn)
    challenges = SqliteChallengeRepository(conn)
    stopped = await challenges.list_for_debate('stopped')
    live = await challenges.pending('live')
  finally:
    await conn.close()

  changed = [(b, a) for b, a in zip(before, after, strict=True) if b != a]
  assert [(a[0], a[1], a[2], a[3]) for _, a in changed] == [
    ('stopped', 'expired', 'debate_stopped', 3),
    ('failed', 'expired', 'debate_failed', 3),
  ]
  assert all(a[4] is not None for _, a in changed)
  # Answered, expired and dropped rows, and live debates, are untouched.
  assert all(b[1] == 'pending' for b, _ in changed)
  assert len(live) == 1
  # The stored timestamp reads back as a challenge.
  assert stopped[0].resolved_at is not None


async def test_migration_on_a_fresh_database(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA table_info(cost_records)') as cursor:
      costs = {row[1] for row in await cursor.fetchall()}
    async with conn.execute(
      'PRAGMA table_info(intervention_citations)'
    ) as cursor:
      citations = {row[1] for row in await cursor.fetchall()}
    async with conn.execute('PRAGMA user_version') as cursor:
      version = await cursor.fetchone()
  finally:
    await conn.close()

  assert 'end_reason' in costs
  assert 'marker' in citations
  assert version is not None
  assert version[0] >= REPAIR_MIGRATION
