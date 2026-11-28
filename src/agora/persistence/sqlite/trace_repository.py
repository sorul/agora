"""SQLite store of the diagnostic debate trace (`debate_trace_events`).

`append` commits after every event, so it must run on a connection of
its own (`SqliteTraceRepository.open`): on a debate run's connection it
could commit or roll back that run's open `transaction` block, which
the transaction rules forbid (see `transaction`). WAL mode serializes
it with the run's `BEGIN IMMEDIATE` blocks, which take milliseconds; a
short busy timeout bounds the wait, and `TraceRecorder` turns a timeout
into a logged, dropped event.
"""

import contextlib
import json
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import aiosqlite
from pydantic import BaseModel, ConfigDict, NonNegativeInt

from agora.observability.trace import TraceEvent, TraceKind

# Milliseconds a trace write waits for another connection's write lock.
TRACE_BUSY_TIMEOUT_MS = 1000

_COLUMNS = (
  'id, debate_id, ts, kind, round_number, intervention_id, agent_id, payload'
)


# Trace events listed as warnings (see `list_warnings`).
_WARNING_FILTER = (
  "kind IN ('repetition', 'budget_paused', 'execution_failed')"
  " OR (kind = 'challenge' AND json_extract(payload, '$.event')"
  " IN ('expired', 'dropped', 'invalid_target'))"
  " OR (kind = 'speaker_selected'"
  " AND (json_extract(payload, '$.fallback_reason') LIKE 'llm_failed:%'"
  " OR json_extract(payload, '$.fallback_reason') LIKE 'llm_rejected:%'))"
  " OR (kind = 'openings_batch'"
  " AND json_extract(payload, '$.event') = 'fallback')"
  " OR (kind = 'memory_updated'"
  " AND json_extract(payload, '$.status') = 'rejected')"
  " OR (kind = 'verification'"
  " AND json_extract(payload, '$.status') = 'failed')"
)


class CacheCounters(BaseModel):
  """Cache use of one debate, counted from its trace events.

  Retrieval: searches traced (`retrieval`) and how many the run's
  retrieval cache answered; a failed or unconfigured retrieval (its
  `error` set) is not a search here, so it never lowers the hit rate.
  Verification: attempts traced (`verification`), verdicts served from
  the verification cache and attempts whose claim extraction came from
  the extraction cache. Lost trace events (the trace is fail-safe) are
  not counted.
  """

  model_config = ConfigDict(frozen=True)

  retrieval_searches: NonNegativeInt = 0
  retrieval_cache_hits: NonNegativeInt = 0
  verification_attempts: NonNegativeInt = 0
  verification_cache_hits: NonNegativeInt = 0
  extraction_cache_hits: NonNegativeInt = 0


class SqliteTraceRepository:
  """Appends and lists a debate's diagnostic events, in recording order."""

  def __init__(
    self, conn: aiosqlite.Connection, *, owns_connection: bool = False
  ) -> None:
    self._conn = conn
    self._owns = owns_connection

  @classmethod
  async def open(
    cls, connect: Callable[[], Awaitable[aiosqlite.Connection]]
  ) -> 'SqliteTraceRepository':
    """A repository over a private connection, closed by `close`."""
    conn = await connect()
    try:
      await conn.execute(f'PRAGMA busy_timeout = {TRACE_BUSY_TIMEOUT_MS}')
    except BaseException:
      await conn.close()
      raise
    return cls(conn, owns_connection=True)

  async def append(self, event: TraceEvent) -> None:
    try:
      await self._conn.execute(
        'INSERT INTO debate_trace_events (debate_id, ts, kind,'
        ' round_number, intervention_id, agent_id, payload, created_at)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (
          event.debate_id,
          event.ts.isoformat(),
          event.kind,
          event.round_number,
          event.intervention_id,
          event.agent_id,
          json.dumps(dict(event.payload), ensure_ascii=False, default=str),
          datetime.now(UTC).isoformat(),
        ),
      )
    except BaseException:
      with contextlib.suppress(sqlite3.Error, ValueError):
        if self._conn.in_transaction:
          await self._conn.rollback()
      raise
    await self._conn.commit()

  async def list_for_debate(self, debate_id: str) -> list[TraceEvent]:
    """Every event of `debate_id`, oldest first (by id)."""
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM debate_trace_events'
      ' WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    return [_event(row) for row in rows]

  async def list_coordinator_decisions(
    self, debate_id: str, *, limit: int | None = None
  ) -> list[TraceEvent]:
    """The coordinator's turn decisions of `debate_id` (its
    `speaker_selected` events: rule, deferred rules, eligible speakers,
    ambiguity, LLM use and fallback reason), oldest first; with `limit`,
    only the latest `limit` of them."""
    return await self._latest("kind = 'speaker_selected'", debate_id, limit)

  async def list_warnings(
    self, debate_id: str, *, limit: int | None = None
  ) -> list[TraceEvent]:
    """Events of `debate_id` worth a moderator's attention, oldest
    first (with `limit`, the latest `limit`): repetition flags, expired,
    dropped or invalid challenges, coordinator LLM failures and
    rejections, budget pauses, execution failures, parallel-opening
    fallbacks, rejected memory summaries and failed verifications."""
    return await self._latest(_WARNING_FILTER, debate_id, limit)

  async def _latest(
    self, condition: str, debate_id: str, limit: int | None
  ) -> list[TraceEvent]:
    query = (
      f'SELECT {_COLUMNS} FROM debate_trace_events'
      f' WHERE debate_id = ? AND ({condition}) ORDER BY id DESC'
    )
    params: tuple[str | int, ...] = (debate_id,)
    if limit is not None:
      query += ' LIMIT ?'
      params = (debate_id, max(0, limit))
    async with self._conn.execute(query, params) as cursor:
      rows = await cursor.fetchall()
    return [_event(row) for row in reversed(list(rows))]

  async def cache_counters(self, debate_id: str) -> CacheCounters:
    """Retrieval, verification and claim-extraction cache counters."""
    async with self._conn.execute(
      'SELECT kind, payload FROM debate_trace_events WHERE debate_id = ?'
      " AND kind IN ('retrieval', 'verification') ORDER BY id",
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    counts = dict.fromkeys(CacheCounters.model_fields, 0)
    for kind, raw in rows:
      payload = json.loads(raw)
      if kind == 'retrieval':
        if payload.get('error') is not None:
          # Failed or unconfigured: no cache answer to count.
          continue
        counts['retrieval_searches'] += 1
        counts['retrieval_cache_hits'] += payload.get('cache_hit') is True
      else:
        counts['verification_attempts'] += 1
        hits = payload.get('verification_cache_hits')
        counts['verification_cache_hits'] += hits if type(hits) is int else 0
        counts['extraction_cache_hits'] += (
          payload.get('extraction_cache_hit') is True
        )
    return CacheCounters(**counts)

  async def close(self) -> None:
    if self._owns:
      await self._conn.close()


def _event(row: aiosqlite.Row) -> TraceEvent:
  kind: TraceKind = row[3]
  payload = json.loads(row[7])
  return TraceEvent(
    id=int(row[0]),
    debate_id=str(row[1]),
    ts=datetime.fromisoformat(row[2]),
    kind=kind,
    round_number=None if row[4] is None else int(row[4]),
    intervention_id=row[5],
    agent_id=row[6],
    payload=payload if isinstance(payload, dict) else {},
  )
