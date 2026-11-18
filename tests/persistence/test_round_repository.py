from datetime import UTC, datetime

import aiosqlite
import pytest

from agora.debate.errors import (
  DebateNotFoundError,
  DuplicateRoundError,
  RoundNotFoundError,
)
from agora.debate.models import Debate, Round, RoundStatus
from agora.debate.ports import RoundRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from tests.persistence.conftest import DEFAULT_PARTIES, seed_parties

T0 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
T1 = datetime(2026, 6, 1, 10, 5, tzinfo=UTC)


@pytest.fixture
async def rounds(conn: aiosqlite.Connection) -> SqliteRoundRepository:
  await seed_parties(conn, *DEFAULT_PARTIES)
  await SqliteDebateRepository(conn).add(
    Debate(id='debate-1', topic='Vivienda', party_ids=('pfn', 'ufs'))
  )
  return SqliteRoundRepository(conn)


def test_implements_port(rounds: SqliteRoundRepository) -> None:
  port: RoundRepository = rounds

  assert port is rounds


async def test_start_complete_and_list_rounds(
  rounds: SqliteRoundRepository,
) -> None:
  started = await rounds.start_round('debate-1', 1, started_at=T0)
  await rounds.complete_round('debate-1', 1, ended_at=T1)
  await rounds.start_round('debate-1', 2, started_at=T1)
  await rounds.complete_round(
    'debate-1', 2, status=RoundStatus.CANCELLED, ended_at=T1
  )

  listed = await rounds.list_rounds('debate-1')

  assert started == Round(debate_id='debate-1', number=1, started_at=T0)
  assert listed == [
    Round(
      debate_id='debate-1',
      number=1,
      status=RoundStatus.COMPLETED,
      started_at=T0,
      ended_at=T1,
    ),
    Round(
      debate_id='debate-1',
      number=2,
      status=RoundStatus.CANCELLED,
      started_at=T1,
      ended_at=T1,
    ),
  ]


async def test_rejects_duplicate_round(rounds: SqliteRoundRepository) -> None:
  await rounds.start_round('debate-1', 1)

  with pytest.raises(DuplicateRoundError):
    await rounds.start_round('debate-1', 1)


async def test_round_requires_debate(rounds: SqliteRoundRepository) -> None:
  with pytest.raises(DebateNotFoundError):
    await rounds.start_round('missing', 1)


async def test_complete_missing_round_raises(
  rounds: SqliteRoundRepository,
) -> None:
  with pytest.raises(RoundNotFoundError):
    await rounds.complete_round('debate-1', 9)


async def test_complete_rejects_running_status(
  rounds: SqliteRoundRepository,
) -> None:
  await rounds.start_round('debate-1', 1)

  with pytest.raises(ValueError, match='terminal'):
    await rounds.complete_round('debate-1', 1, status=RoundStatus.RUNNING)


async def test_reopen_sets_a_closed_round_running_again(
  rounds: SqliteRoundRepository,
) -> None:
  await rounds.start_round('debate-1', 1, started_at=T0)
  await rounds.complete_round(
    'debate-1', 1, status=RoundStatus.CANCELLED, ended_at=T1
  )

  await rounds.reopen_round('debate-1', 1)

  assert await rounds.list_rounds('debate-1') == [
    Round(debate_id='debate-1', number=1, started_at=T0)
  ]
  with pytest.raises(RoundNotFoundError):
    await rounds.reopen_round('debate-1', 9)
