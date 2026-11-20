"""Migration 20 and the challenge repository (no-commit writes)."""

from pathlib import Path

import aiosqlite
import pytest

from agora.debate.challenges import Challenge, ChallengeStatus
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
)
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.migrations import MIGRATIONS
from agora.persistence.sqlite.transaction import transaction
from tests.persistence.test_trace_repository import (
  add_debate,
  table_names,
  user_version,
)


async def add_turn(
  conn: aiosqlite.Connection, debate_id: str, turn_id: str, sequence: int
) -> None:
  await conn.execute(
    'INSERT INTO interventions (id, debate_id, round_number, sequence,'
    ' speaker_id, kind, content, addressed_to, citations, created_at)'
    " VALUES (?, ?, 1, ?, 'aa', 'reply', 'Texto', '[]', '[]',"
    " '2026-11-20T10:00:00+00:00')",
    (turn_id, debate_id, sequence),
  )
  await conn.commit()


def make(
  source: str = 'aa',
  target: str = 'bb',
  *,
  round_number: int = 1,
  kind: str = 'challenge',
) -> Challenge:
  return Challenge.model_validate(
    {
      'debate_id': 'd1',
      'source_intervention_id': 't1',
      'source_agent_id': source,
      'target_agent_id': target,
      'kind': kind,
      'round_number': round_number,
    }
  )


@pytest.fixture
async def repo(conn: aiosqlite.Connection) -> SqliteChallengeRepository:
  await add_debate(conn, 'd1')
  await add_turn(conn, 'd1', 't1', 1)
  await add_turn(conn, 'd1', 't2', 2)
  return SqliteChallengeRepository(conn)


async def test_fresh_database_has_the_challenges_table(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    assert 'challenges' in await table_names(conn)
    assert await user_version(conn) == len(MIGRATIONS) >= 20
  finally:
    await conn.close()


async def test_v19_database_upgrades_keeping_its_debates(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    for version, sql in enumerate(MIGRATIONS[:19], start=1):
      await conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    await add_debate(conn, 'old')
    await add_turn(conn, 'old', 'x1', 1)

    await apply_migrations(conn)

    assert await user_version(conn) == len(MIGRATIONS)
    repo = SqliteChallengeRepository(conn)
    assert await repo.list_for_debate('old') == []
  finally:
    await conn.close()


async def test_writes_run_inside_the_callers_transaction(
  conn: aiosqlite.Connection, repo: SqliteChallengeRepository
) -> None:
  with pytest.raises(RuntimeError):
    async with transaction(conn):
      await repo.insert(make())
      raise RuntimeError('rolled back')

  assert await repo.list_for_debate('d1') == []


async def test_insert_resolve_and_pending(
  conn: aiosqlite.Connection, repo: SqliteChallengeRepository
) -> None:
  async with transaction(conn):
    first = await repo.insert(make())
    second = await repo.insert(make('cc', 'bb', kind='question'))
  assert first.id is not None and second.id is not None

  async with transaction(conn):
    resolved = await repo.resolve(
      [first.id], 't2', debate_id='d1', round_number=2
    )
  async with transaction(conn):
    again = await repo.resolve([first.id], 't2', debate_id='d1', round_number=2)

  [answered] = resolved
  assert answered.status is ChallengeStatus.ANSWERED
  assert (answered.resolved_by_intervention_id, answered.resolved_round) == (
    't2',
    2,
  )
  assert answered.resolved_at is not None
  assert again == []  # Only pending ones move.
  assert [c.id for c in await repo.pending('d1')] == [second.id]


async def test_expire_and_drop(
  conn: aiosqlite.Connection, repo: SqliteChallengeRepository
) -> None:
  async with transaction(conn):
    old = await repo.insert(make(round_number=1))
    recent = await repo.insert(make(round_number=2))

  async with transaction(conn):
    expired = await repo.expire('d1', created_before_round=2, round_number=3)
  assert [(c.id, c.status, c.reason) for c in expired] == [
    (old.id, ChallengeStatus.EXPIRED, 'no_reply')
  ]

  async with transaction(conn):
    dropped = await repo.drop_pending(
      'd1', reason='topic_changed', round_number=3
    )
  assert [(c.id, c.status, c.reason) for c in dropped] == [
    (recent.id, ChallengeStatus.DROPPED, 'topic_changed')
  ]
  assert await repo.pending('d1') == []
  assert len(await repo.list_for_debate('d1')) == 2
