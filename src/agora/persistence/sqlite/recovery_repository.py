"""SQLite implementation of the `RecoveryStore` port (crash recovery)."""

from datetime import datetime

import aiosqlite

from agora.debate.models import DebateStatus, RoundStatus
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

  async def max_sequence(self, debate_id: str) -> int:
    async with self._conn.execute(
      'SELECT COALESCE(MAX(sequence), 0) FROM interventions'
      ' WHERE debate_id = ?',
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
      await self._conn.execute(
        "UPDATE cost_records SET accounting_status = 'incomplete',"
        " estimated = 1 WHERE debate_id = ? AND accounting_status = 'pending'",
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
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()
    return True
