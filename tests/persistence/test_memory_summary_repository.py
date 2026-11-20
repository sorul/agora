"""Migration 21 and the memory summary repository (no-commit add)."""

import sqlite3

import aiosqlite
import pytest

from agora.debate.summaries import (
  MemorySummary,
  MemorySummaryRecord,
  PartyPosition,
  SummaryItem,
  SummaryStatus,
)
from agora.persistence.sqlite.memory_summary_repository import (
  SqliteMemorySummaryRepository,
)
from agora.persistence.sqlite.transaction import transaction
from tests.persistence.test_trace_repository import add_debate


async def make_debate(conn: aiosqlite.Connection) -> None:
  await add_debate(conn, 'd1')


def record(version: int, **update: object) -> MemorySummaryRecord:
  content = MemorySummary(
    current_topic='Vivienda',
    positions=(
      PartyPosition(
        party_id='pa',
        items=(
          SummaryItem(
            text='Más vivienda pública.',
            intervention_ids=('i1',),
            category='opinion',
          ),
        ),
      ),
    ),
  )
  base = MemorySummaryRecord(
    debate_id='d1',
    version=version,
    covers_through_intervention_id='i1',
    covers_through_sequence=1,
    content=content,
    chars=120,
    model='fake/summary',
    llm_call_id='a' * 32,
  )
  return base.model_copy(update=update)


async def test_versions_round_trip_and_latest_valid_skips_rejected(
  conn: aiosqlite.Connection,
) -> None:
  await make_debate(conn)
  repo = SqliteMemorySummaryRepository(conn)
  rejected = record(
    2, status=SummaryStatus.REJECTED, content=None, chars=0, reason='malformed'
  )
  async with transaction(conn):
    await repo.add(record(1))
    await repo.add(rejected)

  valid = await repo.latest_valid('d1')
  latest = await repo.latest('d1')
  stored = await repo.list_for_debate('d1')

  assert valid is not None
  assert valid.model_dump(exclude={'created_at'}) == record(1).model_dump(
    exclude={'created_at'}
  )
  assert latest is not None and latest.reason == 'malformed'
  assert latest.content is None
  assert [r.version for r in stored] == [1, 2]
  assert await repo.latest_valid('other') is None


async def test_a_version_is_unique_per_debate(
  conn: aiosqlite.Connection,
) -> None:
  await make_debate(conn)
  repo = SqliteMemorySummaryRepository(conn)
  async with transaction(conn):
    await repo.add(record(1))

  with pytest.raises(sqlite3.IntegrityError):
    async with transaction(conn):
      await repo.add(record(1))
