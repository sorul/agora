"""SQLite implementation of the `CostRepository` port.

Costs are stored as decimal text and summed in Python, so totals stay exact.
"""

import sqlite3
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

import aiosqlite

from agora.billing.models import AccountingStatus, CostRecord, TokenUsage
from agora.debate.errors import DebateNotFoundError

_FIELDS = (
  'debate_id',
  'agent_id',
  'round_number',
  'intervention_id',
  'purpose',
  'model',
  'prompt_tokens',
  'completion_tokens',
  'cost_eur',
  'estimated',
  'pricing_source',
  'created_at',
  'call_id',
  'accounting_status',
)
_COLUMNS = ', '.join(_FIELDS)
_PLACEHOLDERS = ', '.join('?' for _ in _FIELDS)
_UPDATES = ', '.join(
  f'{name} = excluded.{name}' for name in _FIELDS if name != 'call_id'
)


class SqliteCostRepository:
  """Cost ledger ordered by insertion; `save` updates a call's row."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def add(self, record: CostRecord) -> None:
    await self._write(
      f'INSERT INTO cost_records ({_COLUMNS}) VALUES ({_PLACEHOLDERS})',
      record,
    )

  async def save(self, record: CostRecord) -> None:
    await self._write(
      f'INSERT INTO cost_records ({_COLUMNS}) VALUES ({_PLACEHOLDERS})'
      f' ON CONFLICT (call_id) DO UPDATE SET {_UPDATES}',
      record,
    )

  async def _write(self, sql: str, record: CostRecord) -> None:
    try:
      await self._conn.execute(sql, _to_row(record))
    except sqlite3.IntegrityError as error:
      await self._conn.rollback()
      if error.sqlite_errorname == 'SQLITE_CONSTRAINT_FOREIGNKEY':
        raise DebateNotFoundError(record.debate_id) from error
      raise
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
    return await self._totals('agent_id', debate_id)

  async def totals_by_status(
    self, debate_id: str
  ) -> dict[AccountingStatus, Decimal]:
    totals = await self._totals('accounting_status', debate_id)
    return cast(dict[AccountingStatus, Decimal], totals)

  async def _totals(self, key: str, debate_id: str) -> dict[str, Decimal]:
    async with self._conn.execute(
      f'SELECT {key}, cost_eur FROM cost_records'
      ' WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    totals: dict[str, Decimal] = {}
    for group, cost in rows:
      totals[group] = totals.get(group, Decimal('0')) + Decimal(cost)
    return totals


def _to_row(record: CostRecord) -> tuple[Any, ...]:
  return (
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
    record.call_id,
    record.accounting_status,
  )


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
    call_id=row[12],
    accounting_status=row[13],
  )
