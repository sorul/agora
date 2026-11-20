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

from agora.observability.trace import TraceEvent, TraceKind

# Milliseconds a trace write waits for another connection's write lock.
TRACE_BUSY_TIMEOUT_MS = 1000

_COLUMNS = (
  'id, debate_id, ts, kind, round_number, intervention_id, agent_id, payload'
)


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
    self, debate_id: str
  ) -> list[TraceEvent]:
    """The coordinator's turn decisions of `debate_id` (its
    `speaker_selected` events: rule, deferred rules, eligible speakers,
    ambiguity, LLM use and fallback reason), oldest first."""
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM debate_trace_events'
      " WHERE debate_id = ? AND kind = 'speaker_selected' ORDER BY id",
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    return [_event(row) for row in rows]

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
