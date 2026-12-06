"""SQLite implementation of the `CostRepository` port.

Costs are stored as decimal text and summed in Python, so totals stay exact.
"""

import asyncio
import contextlib
import sqlite3
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

import aiosqlite

from agora.billing.attribution import is_system_agent
from agora.billing.models import (
  AccountingStatus,
  CostRecord,
  TokenUsage,
  UsageStats,
)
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
  'latency_ms',
  'end_reason',
)
_COLUMNS = ', '.join(_FIELDS)
_PLACEHOLDERS = ', '.join('?' for _ in _FIELDS)
_UPDATES = ', '.join(
  f'{name} = excluded.{name}' for name in _FIELDS if name != 'call_id'
)


class SqliteCostRepository:
  """Cost ledger ordered by insertion; `save` updates a call's row.

  `lock` (optional) is the run connection's write lock: every method
  holds it for its statements (a write until its commit, a read until
  its cursor is closed), so concurrent calls (parallel openings) never
  commit a transaction another holder of the lock has open on the same
  connection, nor run a write while another task's read keeps an old
  snapshot open on it (SQLite then refuses the write at once with
  `database is locked`, as another connection wrote since).
  """

  def __init__(
    self, conn: aiosqlite.Connection, *, lock: asyncio.Lock | None = None
  ) -> None:
    self._conn = conn
    self._lock = lock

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

  def _guard(self) -> AbstractAsyncContextManager[object]:
    return contextlib.nullcontext() if self._lock is None else self._lock

  async def _write(self, sql: str, record: CostRecord) -> None:
    async with self._guard():
      try:
        await self._conn.execute(sql, _to_row(record))
      except sqlite3.IntegrityError as error:
        await self._conn.rollback()
        if error.sqlite_errorname == 'SQLITE_CONSTRAINT_FOREIGNKEY':
          raise DebateNotFoundError(record.debate_id) from error
        raise
      await self._conn.commit()

  async def _rows(
    self, sql: str, params: tuple[Any, ...]
  ) -> list[sqlite3.Row | tuple[Any, ...]]:
    async with self._guard(), self._conn.execute(sql, params) as cursor:
      return list(await cursor.fetchall())

  async def list_for_debate(self, debate_id: str) -> list[CostRecord]:
    rows = await self._rows(
      f'SELECT {_COLUMNS} FROM cost_records WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    )
    return [_to_record(row) for row in rows]

  async def list_all(self) -> list[CostRecord]:
    """Every ledger row of every debate, in insertion order."""
    rows = await self._rows(
      f'SELECT {_COLUMNS} FROM cost_records ORDER BY id', ()
    )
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

  async def usage_stats(self, debate_id: str) -> list[UsageStats]:
    """Calls, tokens, cost and mean latency per agent and purpose.

    Sorted by agent id, then purpose. Costs are summed exactly in Python.
    """
    rows = await self._rows(
      'SELECT agent_id, purpose, prompt_tokens, completion_tokens,'
      ' cost_eur, accounting_status, latency_ms FROM cost_records'
      ' WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    )
    groups: dict[tuple[str, str], _UsageAccumulator] = {}
    for agent_id, purpose, prompt, completion, cost, status, latency in rows:
      group = groups.setdefault((agent_id, purpose), _UsageAccumulator())
      group.add(prompt, completion, Decimal(cost), status, latency)
    return [groups[key].stats(*key) for key in sorted(groups)]

  async def _totals(self, key: str, debate_id: str) -> dict[str, Decimal]:
    rows = await self._rows(
      f'SELECT {key}, cost_eur FROM cost_records'
      ' WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    )
    totals: dict[str, Decimal] = {}
    for group, cost in rows:
      totals[group] = totals.get(group, Decimal('0')) + Decimal(cost)
    return totals


class _UsageAccumulator:
  def __init__(self) -> None:
    self.calls = 0
    self.incomplete = 0
    self.prompt = 0
    self.completion = 0
    self.cost = Decimal('0')
    self.latencies: list[int] = []

  def add(
    self,
    prompt: int,
    completion: int,
    cost: Decimal,
    status: str,
    latency: int | None,
  ) -> None:
    self.calls += 1
    self.incomplete += status in ('incomplete', 'pending')
    self.prompt += prompt
    self.completion += completion
    self.cost += cost
    if latency is not None:
      self.latencies.append(latency)

  def stats(self, agent_id: str, purpose: str) -> UsageStats:
    average = (
      sum(self.latencies) / len(self.latencies) if self.latencies else None
    )
    return UsageStats(
      agent_id=agent_id,
      purpose=purpose,
      system_agent=is_system_agent(agent_id),
      calls=self.calls,
      incomplete_calls=self.incomplete,
      prompt_tokens=self.prompt,
      completion_tokens=self.completion,
      cost_eur=self.cost,
      avg_latency_ms=average,
    )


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
    record.latency_ms,
    record.end_reason,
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
    latency_ms=row[14],
    end_reason=row[15],
  )
