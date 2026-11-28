"""SQLite implementation of the `ModeratorCommandRepository` port.

Rows live in `moderator_commands` (migrations 12 and 16). A row is
either settled (`accepted`/`rejected`) or `pending`: recorded before a
task effect and settled afterwards. `get` only sees settled rows; a
pending row keeps its `created_at` in `settled_at` until it is settled.

`save` is the no-commit write used inside a caller-owned transaction
(`transaction.transaction`), next to the effect it records; `add` and
`insert_pending` commit on their own.
"""

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import aiosqlite

from agora.debate.commands import CommandRecord, PendingCommand
from agora.debate.errors import DebateNotFoundError, DuplicateCommandError
from agora.debate.models import DebateStatus

_COLUMNS = (
  'debate_id, command_id, type, payload, status, code, message,'
  ' created_at, settled_at'
)
_PENDING_COLUMNS = (
  'debate_id, command_id, type, payload, observed_status, created_at'
)


@dataclass(frozen=True)
class CommandLogEntry:
  """One recorded command without its payload (diagnostics)."""

  command_id: str
  type: str
  status: str
  code: str | None
  created_at: datetime
  settled_at: datetime | None


class SqliteModeratorCommandRepository:
  """Pending and settled moderator commands (`moderator_commands`)."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def get(self, debate_id: str, command_id: str) -> CommandRecord | None:
    """The settled command, or `None` (unknown or still pending)."""
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM moderator_commands'
      " WHERE debate_id = ? AND command_id = ? AND status != 'pending'",
      (debate_id, command_id),
    ) as cursor:
      row = await cursor.fetchone()
    if row is None:
      return None
    return CommandRecord(
      debate_id=row[0],
      command_id=row[1],
      type=row[2],
      payload=json.loads(row[3]),
      status=row[4],
      code=row[5],
      message=row[6],
      created_at=datetime.fromisoformat(row[7]),
      settled_at=datetime.fromisoformat(row[8]),
    )

  async def list_for_debate(self, debate_id: str) -> list[CommandLogEntry]:
    """Every recorded command of `debate_id` (pending ones included),
    oldest first, without its payload."""
    async with self._conn.execute(
      'SELECT command_id, type, status, code, created_at, settled_at'
      ' FROM moderator_commands WHERE debate_id = ?'
      ' ORDER BY created_at, rowid',
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    return [
      CommandLogEntry(
        command_id=row[0],
        type=row[1],
        status=row[2],
        code=row[3],
        created_at=datetime.fromisoformat(row[4]),
        settled_at=None
        if row[2] == 'pending'
        else datetime.fromisoformat(row[5]),
      )
      for row in rows
    ]

  async def pending(
    self, debate_id: str, command_id: str
  ) -> PendingCommand | None:
    async with self._conn.execute(
      f'SELECT {_PENDING_COLUMNS} FROM moderator_commands'
      " WHERE debate_id = ? AND command_id = ? AND status = 'pending'",
      (debate_id, command_id),
    ) as cursor:
      row = await cursor.fetchone()
    return None if row is None else _pending(row)

  async def pending_commands(self) -> list[PendingCommand]:
    """Every pending command of every debate, oldest first."""
    async with self._conn.execute(
      f'SELECT {_PENDING_COLUMNS} FROM moderator_commands'
      " WHERE status = 'pending' ORDER BY created_at, rowid"
    ) as cursor:
      rows = await cursor.fetchall()
    return [_pending(row) for row in rows]

  async def insert_pending(self, command: PendingCommand) -> None:
    """Record a command before its effect, and commit.

    Raises `DuplicateCommandError` (the id is already recorded, pending
    or settled) or `DebateNotFoundError`.
    """
    observed = command.observed_status
    try:
      await self._execute(
        f'INSERT INTO moderator_commands ({_COLUMNS}, observed_status)'
        " VALUES (?, ?, ?, ?, 'pending', NULL, NULL, ?, ?, ?)",
        (
          command.debate_id,
          command.command_id,
          command.type,
          json.dumps(command.payload),
          command.created_at.isoformat(),
          command.created_at.isoformat(),
          None if observed is None else observed.value,
        ),
        command.debate_id,
        command.command_id,
      )
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()

  async def add(self, record: CommandRecord) -> None:
    """`save`, committed (rolled back on error)."""
    try:
      await self.save(record)
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()

  async def save(self, record: CommandRecord) -> None:
    """Store a settled command, or settle its pending row (keeping the
    pending `created_at`), without committing.

    Raises `DuplicateCommandError` when the id is already settled for
    that debate, or `DebateNotFoundError`.
    """
    if record.command_id is None:
      raise ValueError('only commands with an id are recorded')
    cursor = await self._execute(
      f'INSERT INTO moderator_commands ({_COLUMNS})'
      ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)'
      ' ON CONFLICT (debate_id, command_id) DO UPDATE SET'
      ' status = excluded.status, code = excluded.code,'
      ' message = excluded.message, settled_at = excluded.settled_at'
      " WHERE moderator_commands.status = 'pending'",
      (
        record.debate_id,
        record.command_id,
        record.type,
        json.dumps(record.payload),
        record.status,
        record.code,
        record.message,
        record.created_at.isoformat(),
        record.settled_at.isoformat(),
      ),
      record.debate_id,
      record.command_id,
    )
    if cursor.rowcount == 0:
      # The conflicting row is already settled: nothing changed.
      raise DuplicateCommandError(record.command_id)

  async def _execute(
    self,
    sql: str,
    parameters: Sequence[Any],
    debate_id: str,
    command_id: str,
  ) -> aiosqlite.Cursor:
    try:
      return await self._conn.execute(sql, parameters)
    except sqlite3.IntegrityError as error:
      if error.sqlite_errorname == 'SQLITE_CONSTRAINT_FOREIGNKEY':
        raise DebateNotFoundError(debate_id) from error
      raise DuplicateCommandError(command_id) from error


def _pending(row: Sequence[Any]) -> PendingCommand:
  return PendingCommand(
    debate_id=row[0],
    command_id=row[1],
    type=row[2],
    payload=json.loads(row[3]),
    observed_status=None if row[4] is None else DebateStatus(row[4]),
    created_at=datetime.fromisoformat(row[5]),
  )
