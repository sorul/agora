"""Verifier probes (phase 6.1): S9 transactional closure, S10 registry
isolation."""

import asyncio
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path

import aiosqlite
import pytest

from agora.billing import metered
from agora.billing.budget import BudgetGuard
from agora.billing.metered import forget_cancellation, note_cancellation
from agora.debate.errors import InvalidStatusTransitionError
from agora.debate.models import DebateStatus
from agora.persistence.sqlite import debate_repository as dr
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
  expire_on_terminal,
)
from agora.persistence.sqlite.database import apply_migrations
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.transaction import transaction
from tests.billing.test_metered import (
  MemoryCosts,
  ScriptedStreamLLM,
  make_client,
  run_until_tokens,
)
from tests.persistence.test_challenge_repository import add_turn, make
from tests.persistence.test_trace_repository import add_debate


@pytest.fixture
async def conn(tmp_path: Path) -> AsyncIterator[aiosqlite.Connection]:
  c = await aiosqlite.connect(tmp_path / 'p.db')
  await c.execute('PRAGMA foreign_keys = ON')
  await apply_migrations(c)
  yield c
  await c.close()


async def seed(conn: aiosqlite.Connection) -> SqliteChallengeRepository:
  await add_debate(conn, 'd1')
  await add_turn(conn, 'd1', 't1', 1)
  await conn.execute(
    'INSERT INTO rounds (debate_id, number, status, started_at)'
    " VALUES ('d1', 1, 'completed', '2026-11-20T10:00:00+00:00')"
  )
  await conn.commit()
  repo = SqliteChallengeRepository(conn)
  async with transaction(conn):
    await repo.insert(make())
  return repo


async def status_of(conn: aiosqlite.Connection) -> object:
  row = await (
    await conn.execute("select status from debates where id='d1'")
  ).fetchone()
  assert row is not None
  return row[0]


async def test_failed_challenge_expiry_rolls_back_status(
  conn: aiosqlite.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
  repo = await seed(conn)
  before = await status_of(conn)
  real = expire_on_terminal

  async def boom(
    c: aiosqlite.Connection, debate_id: str, status: DebateStatus
  ) -> None:
    await real(c, debate_id, status)
    raise RuntimeError('disk')

  monkeypatch.setattr(dr, 'expire_on_terminal', boom)
  with pytest.raises(RuntimeError):
    await SqliteDebateRepository(conn).update_status('d1', DebateStatus.STOPPED)
  assert await status_of(conn) == before
  assert [c.status.value for c in await repo.list_for_debate('d1')] == [
    'pending'
  ]


async def test_second_stop_keeps_history(
  conn: aiosqlite.Connection,
) -> None:
  repo = await seed(conn)
  debates = SqliteDebateRepository(conn)
  await debates.update_status('d1', DebateStatus.STOPPED)
  first = await repo.list_for_debate('d1')
  with pytest.raises(InvalidStatusTransitionError):
    await debates.update_status('d1', DebateStatus.STOPPED)
  assert await repo.list_for_debate('d1') == first
  assert first[0].reason == 'debate_stopped'


async def test_note_for_other_debate_does_not_leak() -> None:
  costs = MemoryCosts()
  client = make_client(
    ScriptedStreamLLM(('Hola ',), hang=True),
    costs=costs,
    budget=BudgetGuard(Decimal('1')),
  )
  task = await run_until_tokens(client, 1)
  note_cancellation('other-debate', 'moderator_stop')
  try:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
      await task
  finally:
    forget_cancellation('other-debate')
  [record] = costs.records
  assert record.end_reason == 'cancelled'
  assert record.usage.completion_tokens == 1
  assert metered._CANCELLATIONS == {}
