"""Debate budget changes (`budget_changes`, migration 14).

`apply` replaces `debates.config.max_cost_eur` and appends the history
row in one transaction (`write` does the same inside a caller-owned
transaction, e.g. next to the command record), and only while the
debate is not terminal (the guard and the write are one `UPDATE`), so a
finished, stopped or failed debate never gets a new limit. Amounts are
stored as decimal text.
"""

import json
from datetime import datetime
from decimal import Decimal

import aiosqlite

from agora.debate.budget import BudgetChange
from agora.debate.lifecycle import TERMINAL_STATUSES

_COLUMNS = (
  'debate_id, previous_eur, new_eur, committed_eur, command_id, created_at'
)


class SqliteBudgetRepository:
  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def apply(self, change: BudgetChange) -> bool:
    """Store the new limit and its history row; False (nothing written)
    when the debate is unknown or terminal."""
    try:
      written = await self.write(change)
    except BaseException:
      await self._conn.rollback()
      raise
    if not written:
      await self._conn.rollback()
      return False
    await self._conn.commit()
    return True

  async def write(self, change: BudgetChange) -> bool:
    """`apply` without committing, inside a caller-owned transaction;
    False (nothing written) when the debate is unknown or terminal."""
    terminal = sorted(s.value for s in TERMINAL_STATUSES)
    placeholders = ', '.join('?' for _ in terminal)
    async with self._conn.execute(
      'SELECT config FROM debates WHERE id = ?', (change.debate_id,)
    ) as cursor:
      row = await cursor.fetchone()
    if row is None:
      return False
    config = json.loads(row[0])
    config['max_cost_eur'] = str(change.new_eur)
    cursor = await self._conn.execute(
      'UPDATE debates SET config = ?'
      f' WHERE id = ? AND status NOT IN ({placeholders})',
      (json.dumps(config), change.debate_id, *terminal),
    )
    if cursor.rowcount == 0:
      return False
    await self._conn.execute(
      f'INSERT INTO budget_changes ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?)',
      (
        change.debate_id,
        str(change.previous_eur),
        str(change.new_eur),
        str(change.committed_eur),
        change.command_id,
        change.created_at.isoformat(),
      ),
    )
    return True

  async def list_changes(self, debate_id: str) -> list[BudgetChange]:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM budget_changes WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    return [
      BudgetChange(
        debate_id=row[0],
        previous_eur=Decimal(row[1]),
        new_eur=Decimal(row[2]),
        committed_eur=Decimal(row[3]),
        command_id=row[4],
        created_at=datetime.fromisoformat(row[5]),
      )
      for row in rows
    ]
