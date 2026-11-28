"""SQLite implementation of the `RecoveryStore` port (crash recovery)."""

from datetime import datetime

import aiosqlite

from agora.debate.commands import CommandRecord, PendingCommand
from agora.debate.errors import DebateNotFoundError, DuplicateCommandError
from agora.debate.lifecycle import ensure_transition
from agora.debate.models import DebateStatus, RoundStatus
from agora.persistence.sqlite.moderator_command_repository import (
  SqliteModeratorCommandRepository,
)
from agora.verification.models import RoundVerificationStatus

_UNSETTLED = frozenset(
  {
    RoundVerificationStatus.PENDING.value,
    RoundVerificationStatus.FAILED.value,
    RoundVerificationStatus.PAUSED.value,
  }
)


class SqliteRecoveryRepository:
  """Reconciles one crashed debate per transaction."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def running_debate_ids(self) -> list[str]:
    async with self._conn.execute(
      'SELECT id FROM debates WHERE status = ? ORDER BY created_at, id',
      (DebateStatus.RUNNING.value,),
    ) as cursor:
      return [row[0] for row in await cursor.fetchall()]

  async def pausing_debate_ids(self) -> list[str]:
    async with self._conn.execute(
      'SELECT id FROM debates WHERE status = ? ORDER BY created_at, id',
      (DebateStatus.PAUSING.value,),
    ) as cursor:
      return [row[0] for row in await cursor.fetchall()]

  async def mark_paused(
    self, debate_id: str, *, default_reason: str, ended_at: datetime
  ) -> str | None:
    ensure_transition(
      DebateStatus.PAUSING, DebateStatus.PAUSED, debate_id=debate_id
    )
    try:
      async with self._conn.execute(
        'UPDATE debates SET status = ?,'
        ' status_reason = COALESCE(status_reason, ?)'
        ' WHERE id = ? AND status = ? RETURNING status_reason',
        (
          DebateStatus.PAUSED.value,
          default_reason,
          debate_id,
          DebateStatus.PAUSING.value,
        ),
      ) as cursor:
        row = await cursor.fetchone()
      if row is None:
        await self._conn.rollback()
        return None
      await self._settle_cut_off_work(debate_id, ended_at)
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()
    return str(row[0])

  async def max_sequence(self, debate_id: str) -> int:
    async with self._conn.execute(
      'SELECT COALESCE(MAX(sequence), 0) FROM interventions'
      ' WHERE debate_id = ?',
      (debate_id,),
    ) as cursor:
      row = await cursor.fetchone()
    return 0 if row is None else int(row[0])

  async def max_party_sequence(self, debate_id: str) -> int:
    async with self._conn.execute(
      'SELECT COALESCE(MAX(sequence), 0) FROM interventions'
      " WHERE debate_id = ? AND kind NOT IN ('moderator', 'topic_change')",
      (debate_id,),
    ) as cursor:
      row = await cursor.fetchone()
    return 0 if row is None else int(row[0])

  async def unsettled_verification_round(self, debate_id: str) -> int | None:
    async with self._conn.execute(
      'SELECT number, status FROM rounds WHERE debate_id = ?'
      ' ORDER BY number DESC',
      (debate_id,),
    ) as cursor:
      rounds = list(await cursor.fetchall())
    if not rounds or rounds[0][1] != RoundStatus.COMPLETED.value:
      return None
    if any(row[1] == RoundStatus.RUNNING.value for row in rounds):
      return None
    number = int(rounds[0][0])
    async with self._conn.execute(
      'SELECT status FROM round_verifications'
      ' WHERE debate_id = ? AND round_number = ?',
      (debate_id, number),
    ) as cursor:
      row = await cursor.fetchone()
    if row is None or row[0] not in _UNSETTLED:
      return None
    return number

  async def mark_interrupted(
    self,
    debate_id: str,
    *,
    reason: str,
    ended_at: datetime,
    status: DebateStatus = DebateStatus.INTERRUPTED,
  ) -> bool:
    ensure_transition(DebateStatus.RUNNING, status, debate_id=debate_id)
    # sqlite3 opens one implicit transaction before the first UPDATE; the
    # updates commit (or roll back) together.
    try:
      cursor = await self._conn.execute(
        'UPDATE debates SET status = ?, status_reason = ?'
        ' WHERE id = ? AND status = ?',
        (
          status.value,
          reason,
          debate_id,
          DebateStatus.RUNNING.value,
        ),
      )
      if cursor.rowcount == 0:
        await self._conn.rollback()
        return False
      await self._conn.execute(
        'UPDATE rounds SET status = ?, ended_at = ?'
        ' WHERE debate_id = ? AND status = ?',
        (
          RoundStatus.CANCELLED.value,
          ended_at.isoformat(),
          debate_id,
          RoundStatus.RUNNING.value,
        ),
      )
      await self._settle_cut_off_work(debate_id, ended_at)
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()
    return True

  async def pending_commands(self) -> list[PendingCommand]:
    return await SqliteModeratorCommandRepository(self._conn).pending_commands()

  async def debate_status(self, debate_id: str) -> DebateStatus | None:
    async with self._conn.execute(
      'SELECT status FROM debates WHERE id = ?', (debate_id,)
    ) as cursor:
      row = await cursor.fetchone()
    return None if row is None else DebateStatus(row[0])

  async def settle_command(self, record: CommandRecord) -> bool:
    try:
      await SqliteModeratorCommandRepository(self._conn).add(record)
    except (DuplicateCommandError, DebateNotFoundError):
      return False
    return True

  async def _settle_cut_off_work(
    self, debate_id: str, ended_at: datetime
  ) -> None:
    """Inside the caller's transaction: pending ledger rows become
    incomplete (end reason `interrupted`) and pending verifications
    fail as `interrupted`."""
    await self._conn.execute(
      "UPDATE cost_records SET accounting_status = 'incomplete',"
      " estimated = 1, end_reason = 'interrupted'"
      " WHERE debate_id = ? AND accounting_status = 'pending'",
      (debate_id,),
    )
    # A verification cut off by the crash is never resumed.
    await self._conn.execute(
      "UPDATE round_verifications SET status = 'failed',"
      " error = 'interrupted', completed_at = ?"
      " WHERE debate_id = ? AND status = 'pending'",
      (ended_at.isoformat(), debate_id),
    )
    await self._conn.execute(
      "UPDATE verification_attempts SET status = 'failed',"
      " error = 'interrupted', completed_at = ?"
      " WHERE debate_id = ? AND status = 'pending'",
      (ended_at.isoformat(), debate_id),
    )
