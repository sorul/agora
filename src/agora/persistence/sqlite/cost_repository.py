"""SQLite implementation of the `CostRepository` port.

Costs are stored as decimal text and summed in Python, so totals stay exact.
"""

import sqlite3
from datetime import datetime
from decimal import Decimal
from typing import Any

import aiosqlite

from agora.billing.models import CostRecord, TokenUsage
from agora.debate.errors import DebateNotFoundError

_COLUMNS = (
  'debate_id, agent_id, round_number, intervention_id, purpose, model, '
  'prompt_tokens, completion_tokens, cost_eur, estimated, pricing_source, '
  'created_at'
)


class SqliteCostRepository:
  """Append-only cost ledger, ordered by insertion."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def add(self, record: CostRecord) -> None:
    try:
      await self._conn.execute(
        f'INSERT INTO cost_records ({_COLUMNS})'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
          record.debate_id,
          record.agent_id,
          record.round_number,
          record.intervention_id,
          record.purpose,
          record.model,
          record.usage.prompt_tokens,
          record.usage.completion_tokens,
          str(record.cost_eur),
          int(record.estimated),
          record.pricing_source,
          record.created_at.isoformat(),
        ),
      )
    except sqlite3.IntegrityError as error:
      await self._conn.rollback()
      raise DebateNotFoundError(record.debate_id) from error
    await self._conn.commit()

  async def list_for_debate(self, debate_id: str) -> list[CostRecord]:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM cost_records WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    return [_to_record(row) for row in rows]

  async def total_for_debate(self, debate_id: str) -> Decimal:
    totals = await self.totals_by_agent(debate_id)
    return sum(totals.values(), Decimal('0'))

  async def totals_by_agent(self, debate_id: str) -> dict[str, Decimal]:
    async with self._conn.execute(
      'SELECT agent_id, cost_eur FROM cost_records'
      ' WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    totals: dict[str, Decimal] = {}
    for agent_id, cost in rows:
      totals[agent_id] = totals.get(agent_id, Decimal('0')) + Decimal(cost)
    return totals


def _to_record(row: sqlite3.Row | tuple[Any, ...]) -> CostRecord:
  return CostRecord(
    debate_id=row[0],
    agent_id=row[1],
    round_number=row[2],
    intervention_id=row[3],
    purpose=row[4],
    model=row[5],
    usage=TokenUsage(prompt_tokens=row[6], completion_tokens=row[7]),
    cost_eur=Decimal(row[8]),
    estimated=bool(row[9]),
    pricing_source=row[10],
    created_at=datetime.fromisoformat(row[11]),
  )
