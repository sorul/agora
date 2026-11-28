"""SQLite implementation of the `AnalyticsReader` port (read-only).

Reuses the cost ledger, retrieval log and trace repositories for their
rows and cache counters; only the aggregate queries no other repository
needs (round spans, per-kind counts, trace verdicts and selections)
live here.
"""

from datetime import datetime
from typing import Any

import aiosqlite

from agora.analytics.models import RoundSpan, TraceCounters
from agora.billing.models import CostRecord
from agora.knowledge.models import RetrievalLogEntry
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.retrieval_log_repository import (
  SqliteRetrievalLogRepository,
)
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository

# A debate's span ends with its last round only once every round ended.
_SPANS = (
  'SELECT d.id, d.status, MIN(r.started_at),'
  ' CASE WHEN COUNT(r.number) > 0 AND COUNT(r.number) = COUNT(r.ended_at)'
  ' THEN MAX(r.ended_at) END'
  ' FROM debates d LEFT JOIN rounds r ON r.debate_id = d.id'
)

_TRACE = (
  'SELECT'
  " COALESCE(SUM(CASE WHEN kind = 'verification'"
  " AND json_type(payload, '$.claims_verified') = 'integer'"
  " THEN max(json_extract(payload, '$.claims_verified'), 0) END), 0),"
  " COALESCE(SUM(kind = 'speaker_selected'), 0),"
  " COALESCE(SUM(kind = 'speaker_selected'"
  " AND json_extract(payload, '$.llm_used') IS 1), 0),"
  " COALESCE(SUM(kind = 'speaker_selected'"
  " AND json_extract(payload, '$.llm_called') IS 1"
  " AND json_extract(payload, '$.llm_used') IS NOT 1), 0)"
  ' FROM debate_trace_events WHERE debate_id = ?'
  " AND kind IN ('verification', 'speaker_selected')"
)


class SqliteAnalyticsRepository:
  """Read-only queries over one connection; never writes or commits."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def _fetch(
    self, sql: str, params: tuple[Any, ...] = ()
  ) -> list[aiosqlite.Row]:
    async with self._conn.execute(sql, params) as cursor:
      return list(await cursor.fetchall())

  async def debate_status(self, debate_id: str) -> str | None:
    rows = await self._fetch(
      'SELECT status FROM debates WHERE id = ?', (debate_id,)
    )
    return str(rows[0][0]) if rows else None

  async def cost_records(self, debate_id: str | None) -> list[CostRecord]:
    costs = SqliteCostRepository(self._conn)
    if debate_id is None:
      return await costs.list_all()
    return await costs.list_for_debate(debate_id)

  async def round_spans(self, debate_id: str | None) -> list[RoundSpan]:
    if debate_id is None:
      rows = await self._fetch(f'{_SPANS} GROUP BY d.id ORDER BY d.id')
    else:
      rows = await self._fetch(
        f'{_SPANS} WHERE d.id = ? GROUP BY d.id', (debate_id,)
      )
    return [
      RoundSpan(
        debate_id=str(row[0]),
        status=str(row[1]),
        started_at=_time(row[2]),
        ended_at=_time(row[3]),
      )
      for row in rows
    ]

  async def retrieval_logs(self, debate_id: str) -> list[RetrievalLogEntry]:
    return await SqliteRetrievalLogRepository(self._conn).list_for_debate(
      debate_id
    )

  async def trace_counters(self, debate_id: str) -> TraceCounters:
    caches = await SqliteTraceRepository(self._conn).cache_counters(debate_id)
    [row] = await self._fetch(_TRACE, (debate_id,))
    return TraceCounters(
      retrieval_lookups=caches.retrieval_searches,
      retrieval_cache_hits=caches.retrieval_cache_hits,
      verification_attempts=caches.verification_attempts,
      verdicts=int(row[0]),
      verification_cache_hits=caches.verification_cache_hits,
      extraction_cache_hits=caches.extraction_cache_hits,
      selections=int(row[1]),
      llm_assisted_selections=int(row[2]),
      llm_fallbacks=int(row[3]),
    )

  async def repetition_kinds(self, debate_id: str) -> dict[str, int]:
    return await self._counts('repetition_flags', 'kind', debate_id)

  async def summary_statuses(self, debate_id: str) -> dict[str, int]:
    return await self._counts('memory_summaries', 'status', debate_id)

  async def intervention_count(self, debate_id: str) -> int:
    [row] = await self._fetch(
      'SELECT COUNT(*) FROM interventions WHERE debate_id = ?', (debate_id,)
    )
    return int(row[0])

  async def _counts(
    self, table: str, column: str, debate_id: str
  ) -> dict[str, int]:
    rows = await self._fetch(
      f'SELECT {column}, COUNT(*) FROM {table}'
      f' WHERE debate_id = ? GROUP BY {column}',
      (debate_id,),
    )
    return {str(row[0]): int(row[1]) for row in rows}


def _time(value: str | None) -> datetime | None:
  return None if value is None else datetime.fromisoformat(value)
