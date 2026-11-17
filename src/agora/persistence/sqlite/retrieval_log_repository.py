"""SQLite implementation of the `RetrievalLogRepository` port."""

import json
import sqlite3
from datetime import datetime
from typing import Any

import aiosqlite

from agora.debate.errors import DebateNotFoundError
from agora.knowledge.models import RetrievalLogEntry

_COLUMNS = (
  'debate_id, round_number, agent_id, query_sha256, query_length, '
  'result_count, top_score, chunk_ids, latency_ms, created_at'
)


class SqliteRetrievalLogRepository:
  """Append-only retrieval diagnostics; no query or passage text."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def append(self, entry: RetrievalLogEntry) -> None:
    try:
      await self._conn.execute(
        f'INSERT INTO retrieval_logs ({_COLUMNS})'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
          entry.debate_id,
          entry.round_number,
          entry.agent_id,
          entry.query_sha256,
          entry.query_length,
          entry.result_count,
          entry.top_score,
          json.dumps(list(entry.chunk_ids)),
          entry.latency_ms,
          entry.created_at.isoformat(),
        ),
      )
    except sqlite3.IntegrityError as error:
      await self._conn.rollback()
      raise DebateNotFoundError(entry.debate_id) from error
    await self._conn.commit()

  async def list_for_debate(self, debate_id: str) -> list[RetrievalLogEntry]:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM retrieval_logs WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    return [_to_entry(row) for row in rows]


def _to_entry(row: sqlite3.Row | tuple[Any, ...]) -> RetrievalLogEntry:
  return RetrievalLogEntry(
    debate_id=row[0],
    round_number=row[1],
    agent_id=row[2],
    query_sha256=row[3],
    query_length=row[4],
    result_count=row[5],
    top_score=row[6],
    chunk_ids=tuple(json.loads(row[7])),
    latency_ms=row[8],
    created_at=datetime.fromisoformat(row[9]),
  )
