"""SQLite implementation of the `RoundRepository` port."""

import sqlite3
from datetime import datetime
from typing import Any

import aiosqlite

from agora.debate.errors import (
  DebateNotFoundError,
  DuplicateRoundError,
  RoundNotFoundError,
)
from agora.debate.models import Round, RoundStatus
from agora.shared.types import utc_now


class SqliteRoundRepository:
  """Stores the rounds of each debate, keyed by (debate, number)."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def start_round(
    self,
    debate_id: str,
    number: int,
    *,
    started_at: datetime | None = None,
  ) -> Round:
    round_ = Round(
      debate_id=debate_id, number=number, started_at=started_at or utc_now()
    )
    try:
      await self._conn.execute(
        'INSERT INTO rounds (debate_id, number, status, started_at)'
        ' VALUES (?, ?, ?, ?)',
        (
          round_.debate_id,
          round_.number,
          round_.status.value,
          round_.started_at.isoformat(),
        ),
      )
    except sqlite3.IntegrityError as error:
      await self._conn.rollback()
      if error.sqlite_errorname == 'SQLITE_CONSTRAINT_FOREIGNKEY':
        raise DebateNotFoundError(debate_id) from error
      raise DuplicateRoundError(f'{debate_id}#{number}') from error
    await self._conn.commit()
    return round_

  async def complete_round(
    self,
    debate_id: str,
    number: int,
    *,
    status: RoundStatus = RoundStatus.COMPLETED,
    ended_at: datetime | None = None,
  ) -> None:
    if status is RoundStatus.RUNNING:
      raise ValueError('a round can only be closed with a terminal status')
    ended = (ended_at or utc_now()).isoformat()
    cursor = await self._conn.execute(
      'UPDATE rounds SET status = ?, ended_at = ?'
      ' WHERE debate_id = ? AND number = ?',
      (status.value, ended, debate_id, number),
    )
    await self._conn.commit()
    if cursor.rowcount == 0:
      raise RoundNotFoundError(f'{debate_id}#{number}')

  async def reopen_round(self, debate_id: str, number: int) -> None:
    cursor = await self._conn.execute(
      'UPDATE rounds SET status = ?, ended_at = NULL'
      ' WHERE debate_id = ? AND number = ?',
      (RoundStatus.RUNNING.value, debate_id, number),
    )
    await self._conn.commit()
    if cursor.rowcount == 0:
      raise RoundNotFoundError(f'{debate_id}#{number}')

  async def list_rounds(self, debate_id: str) -> list[Round]:
    async with self._conn.execute(
      'SELECT debate_id, number, status, started_at, ended_at FROM rounds'
      ' WHERE debate_id = ? ORDER BY number',
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    return [_to_round(row) for row in rows]


def _to_round(row: sqlite3.Row | tuple[Any, ...]) -> Round:
  return Round(
    debate_id=row[0],
    number=row[1],
    status=RoundStatus(row[2]),
    started_at=datetime.fromisoformat(row[3]),
    ended_at=None if row[4] is None else datetime.fromisoformat(row[4]),
  )
