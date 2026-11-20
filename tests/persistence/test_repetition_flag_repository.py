"""Migration 22, the repetition flag repository (no-commit writes) and
dropping a repeated challenge."""

from pathlib import Path

import aiosqlite
import pytest

from agora.debate.challenges import ChallengeStatus
from agora.debate.repetition import REPEATED_ANSWERED_REASON, RepetitionFlag
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
)
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.migrations import MIGRATIONS
from agora.persistence.sqlite.repetition_flag_repository import (
  SqliteRepetitionFlagRepository,
)
from agora.persistence.sqlite.transaction import transaction
from tests.persistence.test_challenge_repository import add_turn, make
from tests.persistence.test_trace_repository import (
  add_debate,
  table_names,
  user_version,
)


def flag(**update: object) -> RepetitionFlag:
  return RepetitionFlag.model_validate(
    {
      'debate_id': 'd1',
      'intervention_id': 't2',
      'speaker_id': 'aa',
      'kind': 'near_duplicate',
      'ngram_score': 0.61,
      'embedding_score': 0.951,
      'compared_intervention_id': 't1',
      'reason': 'near duplicate of its intervention #1',
      **update,
    }
  )


@pytest.fixture
async def repo(conn: aiosqlite.Connection) -> SqliteRepetitionFlagRepository:
  await add_debate(conn, 'd1')
  await add_turn(conn, 'd1', 't1', 1)
  await add_turn(conn, 'd1', 't2', 2)
  return SqliteRepetitionFlagRepository(conn)


async def test_fresh_database_has_the_repetition_flags_table(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    assert 'repetition_flags' in await table_names(conn)
    assert await user_version(conn) == len(MIGRATIONS) >= 22
  finally:
    await conn.close()


async def test_v21_database_upgrades_keeping_its_debates(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    for version, sql in enumerate(MIGRATIONS[:21], start=1):
      await conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    await add_debate(conn, 'old')
    await add_turn(conn, 'old', 'x1', 1)

    await apply_migrations(conn)

    assert await user_version(conn) == len(MIGRATIONS)
    repo = SqliteRepetitionFlagRepository(conn)
    assert await repo.list_for_debate('old') == []
  finally:
    await conn.close()


async def test_flags_round_trip(
  conn: aiosqlite.Connection, repo: SqliteRepetitionFlagRepository
) -> None:
  async with transaction(conn):
    first = await repo.add(flag())
    second = await repo.add(
      flag(
        kind='circular_exchange',
        counterpart_id='bb',
        embedding_score=None,
        after_topic_change=True,
      )
    )

  assert first.id is not None and second.id == first.id + 1
  assert await repo.list_for_debate('d1') == [first, second]
  assert await repo.for_intervention('d1', 't2') == [first, second]
  assert await repo.for_intervention('d1', 't1') == []


async def test_writes_run_inside_the_callers_transaction(
  conn: aiosqlite.Connection, repo: SqliteRepetitionFlagRepository
) -> None:
  with pytest.raises(RuntimeError):
    async with transaction(conn):
      await repo.add(flag())
      raise RuntimeError('rolled back')

  assert await repo.list_for_debate('d1') == []


async def test_dropping_a_repeated_challenge(
  conn: aiosqlite.Connection, repo: SqliteRepetitionFlagRepository
) -> None:
  challenges = SqliteChallengeRepository(conn)
  async with transaction(conn):
    kept = await challenges.insert(make())
    repeated = await challenges.insert(make())
  assert kept.id is not None and repeated.id is not None

  async with transaction(conn):
    dropped = await challenges.drop(
      [repeated.id],
      debate_id='d1',
      reason=REPEATED_ANSWERED_REASON,
      round_number=2,
    )

  [row] = dropped
  assert row.id == repeated.id
  assert row.status is ChallengeStatus.DROPPED
  assert row.reason == 'repeated_answered' and row.resolved_round == 2
  assert [c.id for c in await challenges.pending('d1')] == [kept.id]
  assert (
    await challenges.drop([], debate_id='d1', reason='x', round_number=2) == []
  )
