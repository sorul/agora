"""SQLite implementation of the `ModeratorCommandRepository` port."""

import json
import sqlite3
from datetime import datetime

import aiosqlite

from agora.debate.commands import CommandRecord
from agora.debate.errors import DebateNotFoundError, DuplicateCommandError

_COLUMNS = (
  'debate_id, command_id, type, payload, status, code, message,'
  ' created_at, settled_at'
)


class SqliteModeratorCommandRepository:
  """Settled moderator commands (`moderator_commands`, migration 12)."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def get(self, debate_id: str, command_id: str) -> CommandRecord | None:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM moderator_commands'
      ' WHERE debate_id = ? AND command_id = ?',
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

  async def add(self, record: CommandRecord) -> None:
    if record.command_id is None:
      raise ValueError('only commands with an id are recorded')
    try:
      await self._conn.execute(
        f'INSERT INTO moderator_commands ({_COLUMNS})'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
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
      )
    except sqlite3.IntegrityError as error:
      await self._conn.rollback()
      if error.sqlite_errorname == 'SQLITE_CONSTRAINT_FOREIGNKEY':
        raise DebateNotFoundError(record.debate_id) from error
      raise DuplicateCommandError(record.command_id) from error
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()
