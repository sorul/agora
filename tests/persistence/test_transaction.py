"""The unit-of-work helper and the no-commit repository writes it
groups (SQLite under `tmp_path`)."""

import asyncio
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite
import pytest

from agora.debate.errors import DuplicateInterventionError
from agora.debate.models import Debate, Intervention, InterventionKind
from agora.debate.ports import UnitOfWork
from agora.persistence.sqlite.database import open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.transaction import (
  NestedTransactionError,
  SqliteUnitOfWork,
  transaction,
)
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import ClaimResolution, claim_ref
from tests.persistence.conftest import DEFAULT_PARTIES, seed_parties
from tests.persistence.test_verification_repository import (
  _claim,
  _contradicted,
  _round,
)

T0 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


class Boom(Exception):
  pass


def turn(
  intervention_id: str, round_number: int, sequence: int
) -> Intervention:
  return Intervention(
    id=intervention_id,
    debate_id='debate-1',
    round_number=round_number,
    sequence=sequence,
    speaker_id='pfn',
    kind=InterventionKind.OPENING,
    content='Rectifico mi afirmación anterior.',
  )


@pytest.fixture
async def seeded(conn: aiosqlite.Connection) -> aiosqlite.Connection:
  """A debate whose round 1 holds one contradicted claim of `pfn`."""
  await seed_parties(conn, *DEFAULT_PARTIES)
  debates = SqliteDebateRepository(conn)
  await debates.add(
    Debate(id='debate-1', topic='Vivienda', party_ids=('pfn', 'ufs'))
  )
  await debates.append_intervention(turn('i1', 1, 1))
  await SqliteVerificationRepository(conn).save_round(
    _round(claim_count=1), [_claim('c1')], [_contradicted('c1')]
  )
  return conn


async def count(path: Path, table: str) -> int:
  """Rows of `table` seen from another connection (committed only)."""
  other = await open_database(path)
  try:
    async with other.execute(f'SELECT COUNT(*) FROM {table}') as cursor:
      row = await cursor.fetchone()
  finally:
    await other.close()
  assert row is not None
  return int(row[0])


async def write(conn: aiosqlite.Connection, intervention: Intervention) -> bool:
  """The intervention and its correction of `c1`, without committing."""
  await SqliteDebateRepository(conn).insert_intervention(intervention)
  return await SqliteVerificationRepository(conn).record_correction(
    'c1',
    ClaimResolution.CORRECTED,
    intervention_id=intervention.id,
    ref=claim_ref('c1'),
    resolved_at=T0,
  )


def test_sqlite_unit_of_work_implements_the_port(
  conn: aiosqlite.Connection,
) -> None:
  port: UnitOfWork = SqliteUnitOfWork(conn)
  assert port is not None


async def test_commits_on_success(
  seeded: aiosqlite.Connection, tmp_path: Path
) -> None:
  async with transaction(seeded):
    assert seeded.in_transaction
    assert await write(seeded, turn('i2', 2, 2)) is True

  assert not seeded.in_transaction
  assert await count(tmp_path / 'agora.db', 'interventions') == 2
  assert await count(tmp_path / 'agora.db', 'intervention_corrections') == 1


async def test_rolls_back_on_an_exception(
  seeded: aiosqlite.Connection, tmp_path: Path
) -> None:
  with pytest.raises(Boom):
    async with transaction(seeded):
      await write(seeded, turn('i2', 2, 2))
      raise Boom

  assert not seeded.in_transaction
  assert await count(tmp_path / 'agora.db', 'interventions') == 1
  assert await count(tmp_path / 'agora.db', 'intervention_corrections') == 0
  [claim] = await SqliteVerificationRepository(seeded).list_claims('debate-1')
  assert claim.resolution is ClaimResolution.OPEN


async def test_rolls_back_on_cancellation(
  seeded: aiosqlite.Connection, tmp_path: Path
) -> None:
  inside = asyncio.Event()

  async def hold() -> None:
    async with transaction(seeded):
      await write(seeded, turn('i2', 2, 2))
      inside.set()
      await asyncio.Event().wait()

  task = asyncio.create_task(hold())
  await inside.wait()
  task.cancel()
  with pytest.raises(asyncio.CancelledError):
    await task

  assert not seeded.in_transaction
  assert await count(tmp_path / 'agora.db', 'interventions') == 1
  assert await count(tmp_path / 'agora.db', 'intervention_corrections') == 0


async def test_takes_the_write_lock_on_entry(
  seeded: aiosqlite.Connection, tmp_path: Path
) -> None:
  other = await aiosqlite.connect(tmp_path / 'agora.db', timeout=0)
  try:
    async with transaction(seeded):
      # `BEGIN IMMEDIATE`: no other writer can start, even before the
      # first write of this transaction.
      with pytest.raises(sqlite3.OperationalError, match='locked'):
        await other.execute('BEGIN IMMEDIATE')
  finally:
    await other.close()


async def test_nested_use_is_refused_and_the_outer_rolls_back(
  seeded: aiosqlite.Connection, tmp_path: Path
) -> None:
  with pytest.raises(NestedTransactionError):
    async with transaction(seeded):
      await write(seeded, turn('i2', 2, 2))
      async with transaction(seeded):
        pass  # pragma: no cover

  assert not seeded.in_transaction
  assert await count(tmp_path / 'agora.db', 'interventions') == 1


async def test_a_pending_implicit_transaction_is_refused(
  seeded: aiosqlite.Connection,
) -> None:
  await seeded.execute(
    "UPDATE debates SET topic = 'Otro' WHERE id = 'debate-1'"
  )
  assert seeded.in_transaction

  with pytest.raises(NestedTransactionError):
    async with transaction(seeded):
      pass  # pragma: no cover
  await seeded.rollback()


async def test_a_replayed_turn_never_duplicates_its_corrections(
  seeded: aiosqlite.Connection, tmp_path: Path
) -> None:
  async with transaction(seeded):
    await write(seeded, turn('i2', 2, 2))

  # The same turn again (a replay): refused as a whole.
  with pytest.raises(DuplicateInterventionError):
    async with transaction(seeded):
      await write(seeded, turn('i2', 2, 2))
  # The same pair twice in one transaction is stored once.
  async with transaction(seeded):
    assert await write(seeded, turn('i3', 2, 3)) is False
    repo = SqliteVerificationRepository(seeded)
    assert (
      await repo.record_correction(
        'c1',
        ClaimResolution.CORRECTED,
        intervention_id='i3',
        ref=claim_ref('c1'),
        resolved_at=T0,
      )
      is False
    )

  rows = await SqliteVerificationRepository(seeded).list_corrections('debate-1')
  assert [(r.intervention_id, r.claim_id) for r in rows] == [
    ('i2', 'c1'),
    ('i3', 'c1'),
  ]
  [claim] = await SqliteVerificationRepository(seeded).list_claims('debate-1')
  # Forward-only: the first correction stays the resolving one.
  assert claim.resolution is ClaimResolution.CORRECTED
  assert claim.resolved_by_intervention_id == 'i2'
  assert await count(tmp_path / 'agora.db', 'interventions') == 3
