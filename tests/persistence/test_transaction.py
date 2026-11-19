"""The unit-of-work helper and the no-commit repository writes it
groups (SQLite under `tmp_path`)."""

import asyncio
import sqlite3
import threading
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from agora.debate.errors import DuplicateInterventionError
from agora.debate.models import Debate, Intervention, InterventionKind
from agora.debate.ports import UnitOfWork
from agora.orchestration.correction_stream import CorrectionMarker
from agora.orchestration.corrections import (
  PlannedCorrection,
  record_corrections,
)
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
from agora.verification.models import (
  ClaimResolution,
  VerificationStatus,
  claim_ref,
)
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


class Worker:
  """Holds the connection's worker thread on a gate, so the statements
  queued behind it stay pending until `release`."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self.conn = conn
    self.gate = threading.Event()
    self.held: asyncio.Future[Any] | None = None

  async def hold(self) -> None:
    await self.conn.create_function('agora_hold', 0, lambda: self.gate.wait(30))
    self.held = asyncio.ensure_future(self.conn.execute('SELECT agora_hold()'))
    # Let the statement reach the worker's queue.
    await asyncio.sleep(0)

  async def release(self) -> None:
    self.gate.set()
    if self.held is not None:
      await self.held


@pytest.fixture
async def worker(seeded: aiosqlite.Connection) -> AsyncIterator[Worker]:
  held = Worker(seeded)
  yield held
  await held.release()


async def spin() -> None:
  for _ in range(10):
    await asyncio.sleep(0)


async def test_a_cancel_while_beginning_leaves_no_transaction(
  seeded: aiosqlite.Connection, worker: Worker
) -> None:
  entered: list[bool] = []

  async def open_it() -> None:
    async with transaction(seeded):
      entered.append(True)  # pragma: no cover

  await worker.hold()
  task = asyncio.create_task(open_it())
  await spin()  # `BEGIN IMMEDIATE` is queued behind the held worker.
  task.cancel()
  await spin()
  await worker.release()
  with pytest.raises(asyncio.CancelledError):
    await task
  # Everything queued so far (the BEGIN included) has run.
  await seeded.execute('SELECT 1')

  assert entered == []
  assert not seeded.in_transaction


async def test_a_cancel_while_committing_waits_for_the_commit(
  seeded: aiosqlite.Connection, worker: Worker, tmp_path: Path
) -> None:
  committing = asyncio.Event()

  async def hold() -> None:
    async with transaction(seeded):
      await write(seeded, turn('i2', 2, 2))
      await worker.hold()
      committing.set()

  task = asyncio.create_task(hold())
  await committing.wait()
  await spin()  # The commit is queued behind the held worker.
  task.cancel()
  await spin()

  # The cancellation surfaces only once the commit's outcome is known.
  assert not task.done()
  await worker.release()
  with pytest.raises(asyncio.CancelledError):
    await task
  assert not seeded.in_transaction
  assert await count(tmp_path / 'agora.db', 'interventions') == 2
  assert await count(tmp_path / 'agora.db', 'intervention_corrections') == 1


@pytest.fixture
async def two_claims(conn: aiosqlite.Connection) -> aiosqlite.Connection:
  """A debate whose round 1 holds two contradicted claims of `pfn`."""
  await seed_parties(conn, *DEFAULT_PARTIES)
  debates = SqliteDebateRepository(conn)
  await debates.add(
    Debate(id='debate-1', topic='Vivienda', party_ids=('pfn', 'ufs'))
  )
  await debates.append_intervention(turn('i1', 1, 1))
  await SqliteVerificationRepository(conn).save_round(
    _round(claim_count=2),
    [_claim('c1'), _claim('c2')],
    [_contradicted('c1'), _contradicted('c2')],
  )
  return conn


def plan(*claim_ids: str) -> list[PlannedCorrection]:
  """Corrections planned (read) before the transaction opens."""
  return [
    PlannedCorrection(
      claim_id, CorrectionMarker(claim_ref(claim_id), ClaimResolution.CORRECTED)
    )
    for claim_id in claim_ids
  ]


async def on_another_connection(path: Path, *statements: str) -> None:
  other = await open_database(path)
  try:
    for statement in statements:
      await other.execute(statement)
    await other.commit()
  finally:
    await other.close()


async def test_a_claim_no_longer_contradicted_is_not_resolved(
  seeded: aiosqlite.Connection, tmp_path: Path
) -> None:
  planned = plan('c1')
  # Between the plan and the write, the verdict changes.
  await on_another_connection(
    tmp_path / 'agora.db',
    'UPDATE claims SET status ='
    f" '{VerificationStatus.INSUFFICIENT_EVIDENCE.value}' WHERE id = 'c1'",
  )

  intervention = turn('i2', 2, 2)
  repo = SqliteVerificationRepository(seeded)
  async with transaction(seeded):
    await SqliteDebateRepository(seeded).insert_intervention(intervention)
    moved = await record_corrections(repo, intervention, planned)

  assert moved == []
  assert await repo.list_corrections('debate-1') == []
  [claim] = await repo.list_claims('debate-1')
  assert claim.resolution is ClaimResolution.OPEN
  assert claim.resolved_by_intervention_id is None


async def test_a_claim_resolved_meanwhile_keeps_its_first_resolution(
  seeded: aiosqlite.Connection, tmp_path: Path
) -> None:
  planned = plan('c1')
  # Between the plan and the write, another turn resolves the claim.
  await SqliteDebateRepository(seeded).append_intervention(turn('i3', 2, 2))
  other = await open_database(tmp_path / 'agora.db')
  try:
    await SqliteVerificationRepository(other).apply_correction(
      'c1',
      ClaimResolution.CORRECTED,
      intervention_id='i3',
      ref=claim_ref('c1'),
      resolved_at=T0,
    )
  finally:
    await other.close()

  intervention = turn('i2', 2, 3)
  repo = SqliteVerificationRepository(seeded)
  async with transaction(seeded):
    await SqliteDebateRepository(seeded).insert_intervention(intervention)
    moved = await record_corrections(repo, intervention, planned)

  assert moved == []
  [claim] = await repo.list_claims('debate-1')
  assert claim.resolution is ClaimResolution.CORRECTED
  assert claim.resolved_by_intervention_id == 'i3'
  rows = await repo.list_corrections('debate-1')
  assert sorted((r.intervention_id, r.claim_id) for r in rows) == [
    ('i2', 'c1'),
    ('i3', 'c1'),
  ]


@pytest.fixture
def failing_second_correction(
  monkeypatch: pytest.MonkeyPatch,
) -> Iterator[list[str]]:
  """Fails the correction insert of `c2`; yields the claims whose
  resolution UPDATE ran before it."""
  updated: list[str] = []
  original = aiosqlite.Connection.execute

  def execute(
    self: aiosqlite.Connection, sql: str, parameters: Any = None
  ) -> Any:
    if sql.startswith('UPDATE claims SET resolution'):
      updated.append(parameters[-1])
    if sql.startswith('INSERT INTO intervention_corrections') and (
      parameters[2] == 'c2'
    ):
      raise Boom
    return original(self, sql, parameters)

  monkeypatch.setattr(aiosqlite.Connection, 'execute', execute)
  yield updated


async def test_a_failure_on_the_second_correction_rolls_back_everything(
  two_claims: aiosqlite.Connection,
  failing_second_correction: list[str],
  tmp_path: Path,
) -> None:
  intervention = turn('i2', 2, 2)
  repo = SqliteVerificationRepository(two_claims)

  with pytest.raises(Boom):
    async with transaction(two_claims):
      await SqliteDebateRepository(two_claims).insert_intervention(intervention)
      await record_corrections(repo, intervention, plan('c1', 'c2'))

  assert failing_second_correction == ['c1']
  assert not two_claims.in_transaction
  assert await count(tmp_path / 'agora.db', 'interventions') == 1
  assert await count(tmp_path / 'agora.db', 'intervention_corrections') == 0
  for claim in await repo.list_claims('debate-1'):
    assert claim.resolution is ClaimResolution.OPEN
