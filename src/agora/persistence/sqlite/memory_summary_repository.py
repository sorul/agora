"""SQLite implementation of the `MemorySummaryRepository` port
(`memory_summaries`, migration 21).

`add` is no-commit: it runs inside the short transaction the memory
keeper opens after the summarizer answered (never around the LLM call).
"""

from datetime import datetime
from typing import Any

import aiosqlite

from agora.debate.summaries import (
  MemorySummary,
  MemorySummaryRecord,
  SummaryStatus,
)

_COLUMNS = (
  'debate_id, version, covers_through_intervention_id,'
  ' covers_through_sequence, content, chars, status, reason, model,'
  ' llm_call_id, created_at'
)


class SqliteMemorySummaryRepository:
  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def add(self, record: MemorySummaryRecord) -> None:
    content = (
      None if record.content is None else record.content.model_dump_json()
    )
    await self._conn.execute(
      f'INSERT INTO memory_summaries ({_COLUMNS})'
      ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
      (
        record.debate_id,
        record.version,
        record.covers_through_intervention_id,
        record.covers_through_sequence,
        content,
        record.chars,
        record.status.value,
        record.reason,
        record.model,
        record.llm_call_id,
        record.created_at.isoformat(),
      ),
    )

  async def latest(self, debate_id: str) -> MemorySummaryRecord | None:
    return await self._one(
      'WHERE debate_id = ? ORDER BY version DESC LIMIT 1', (debate_id,)
    )

  async def latest_valid(self, debate_id: str) -> MemorySummaryRecord | None:
    return await self._one(
      "WHERE debate_id = ? AND status = 'valid' ORDER BY version DESC LIMIT 1",
      (debate_id,),
    )

  async def list_for_debate(self, debate_id: str) -> list[MemorySummaryRecord]:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM memory_summaries WHERE debate_id = ?'
      ' ORDER BY version',
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    return [_record(row) for row in rows]

  async def _one(
    self, where: str, params: tuple[Any, ...]
  ) -> MemorySummaryRecord | None:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM memory_summaries {where}', params
    ) as cursor:
      row = await cursor.fetchone()
    return None if row is None else _record(row)


def _record(row: Any) -> MemorySummaryRecord:
  content = row[4]
  return MemorySummaryRecord(
    debate_id=row[0],
    version=row[1],
    covers_through_intervention_id=row[2],
    covers_through_sequence=row[3],
    content=None
    if content is None
    else MemorySummary.model_validate_json(content),
    chars=row[5],
    status=SummaryStatus(row[6]),
    reason=row[7],
    model=row[8],
    llm_call_id=row[9],
    created_at=datetime.fromisoformat(row[10]),
  )
