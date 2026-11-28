"""SQLite implementation of the `ExternalSourceRepository` port.

External evidence lives in its own tables (migration 27), apart from the
document corpus; nothing here touches `documents` or the vector index.
"""

import asyncio
import contextlib
import json
import sqlite3
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from datetime import date, datetime
from typing import Any

import aiosqlite

from agora.debate.errors import DebateNotFoundError
from agora.search.models import ExternalSource, SearchRecord

_SOURCE_FIELDS = (
  'source_id',
  'url',
  'title',
  'publisher',
  'published_date',
  'last_updated',
  'retrieved_at',
  'excerpt',
  'source_kind',
  'provider',
  'query_hash',
)
_SOURCE_COLUMNS = ', '.join(_SOURCE_FIELDS)
_SEARCH_FIELDS = (
  'debate_id',
  'query',
  'query_hash',
  'scope',
  'agent_id',
  'provider',
  'status',
  'result_count',
  'dropped_count',
  'source_ids',
  'cost_call_id',
  'error',
  'created_at',
)
_SEARCH_COLUMNS = ', '.join(_SEARCH_FIELDS)


class SqliteExternalSourceRepository:
  """`lock` (optional) is the run connection's write lock, as in
  `SqliteCostRepository`."""

  def __init__(
    self, conn: aiosqlite.Connection, *, lock: asyncio.Lock | None = None
  ) -> None:
    self._conn = conn
    self._lock = lock

  def _guard(self) -> AbstractAsyncContextManager[object]:
    return contextlib.nullcontext() if self._lock is None else self._lock

  async def _rows(self, sql: str, params: Sequence[Any]) -> list[Any]:
    async with self._guard(), self._conn.execute(sql, params) as cursor:
      return list(await cursor.fetchall())

  async def _write(
    self, debate_id: str, sql: str, rows: list[tuple[Any, ...]]
  ) -> None:
    async with self._guard():
      try:
        await self._conn.executemany(sql, rows)
      except sqlite3.IntegrityError as error:
        await self._conn.rollback()
        if error.sqlite_errorname == 'SQLITE_CONSTRAINT_FOREIGNKEY':
          raise DebateNotFoundError(debate_id) from error
        raise
      except BaseException:
        await self._conn.rollback()
        raise
      await self._conn.commit()

  async def save_sources(
    self, sources: list[ExternalSource], *, debate_id: str
  ) -> list[ExternalSource]:
    if not sources:
      return []
    placeholders = ', '.join('?' for _ in range(len(_SOURCE_FIELDS) + 1))
    await self._write(
      debate_id,
      f'INSERT INTO external_sources (debate_id, {_SOURCE_COLUMNS})'
      f' VALUES ({placeholders})'
      ' ON CONFLICT (debate_id, source_id) DO NOTHING',
      [(debate_id, *_source_row(s)) for s in sources],
    )
    return await self.get_sources(debate_id, [s.source_id for s in sources])

  async def add_search(self, record: SearchRecord) -> None:
    placeholders = ', '.join('?' for _ in _SEARCH_FIELDS)
    await self._write(
      record.debate_id,
      f'INSERT INTO external_searches ({_SEARCH_COLUMNS})'
      f' VALUES ({placeholders})',
      [_search_row(record)],
    )

  async def list_sources(self, debate_id: str) -> list[ExternalSource]:
    rows = await self._rows(
      f'SELECT {_SOURCE_COLUMNS} FROM external_sources'
      ' WHERE debate_id = ? ORDER BY retrieved_at, rowid',
      (debate_id,),
    )
    return [_source(row) for row in rows]

  async def get_sources(
    self, debate_id: str, source_ids: list[str]
  ) -> list[ExternalSource]:
    if not source_ids:
      return []
    marks = ', '.join('?' for _ in source_ids)
    rows = await self._rows(
      f'SELECT {_SOURCE_COLUMNS} FROM external_sources'
      f' WHERE debate_id = ? AND source_id IN ({marks})',
      (debate_id, *source_ids),
    )
    found = {s.source_id: s for s in map(_source, rows)}
    return [found[i] for i in source_ids if i in found]

  async def list_searches(self, debate_id: str) -> list[SearchRecord]:
    rows = await self._rows(
      f'SELECT {_SEARCH_COLUMNS} FROM external_searches'
      ' WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    )
    return [_search(row) for row in rows]

  async def cited_by(self, debate_id: str) -> dict[str, list[str]]:
    """The speakers citing each source of the debate in an intervention,
    each listed once, in intervention order."""
    rows = await self._rows(
      'SELECT c.source_id, i.speaker_id'
      ' FROM intervention_external_citations c'
      ' JOIN interventions i ON i.id = c.intervention_id'
      ' WHERE c.debate_id = ? ORDER BY i.sequence, c.position',
      (debate_id,),
    )
    citing: dict[str, list[str]] = {}
    for source_id, speaker_id in rows:
      speakers = citing.setdefault(source_id, [])
      if speaker_id not in speakers:
        speakers.append(speaker_id)
    return citing

  async def completed_search(
    self, debate_id: str, query_hash: str
  ) -> SearchRecord | None:
    rows = await self._rows(
      f'SELECT {_SEARCH_COLUMNS} FROM external_searches'
      " WHERE debate_id = ? AND query_hash = ? AND status = 'completed'"
      ' ORDER BY id LIMIT 1',
      (debate_id, query_hash),
    )
    return _search(rows[0]) if rows else None

  async def count_searches(
    self, debate_id: str, *, scope: str | None = None
  ) -> int:
    if scope is None:
      rows = await self._rows(
        'SELECT COUNT(*) FROM external_searches WHERE debate_id = ?',
        (debate_id,),
      )
    else:
      rows = await self._rows(
        'SELECT COUNT(*) FROM external_searches'
        ' WHERE debate_id = ? AND scope = ?',
        (debate_id, scope),
      )
    return int(rows[0][0])


def _iso(value: date | None) -> str | None:
  return None if value is None else value.isoformat()


def _date(value: str | None) -> date | None:
  return None if value is None else date.fromisoformat(value)


def _source_row(source: ExternalSource) -> tuple[Any, ...]:
  return (
    source.source_id,
    source.url,
    source.title,
    source.publisher,
    _iso(source.published_date),
    _iso(source.last_updated),
    source.retrieved_at.isoformat(),
    source.excerpt,
    source.source_kind,
    source.provider,
    source.query_hash,
  )


def _source(row: Any) -> ExternalSource:
  values = dict(zip(_SOURCE_FIELDS, row, strict=True))
  return ExternalSource.model_validate(
    {
      **values,
      'published_date': _date(values['published_date']),
      'last_updated': _date(values['last_updated']),
      'retrieved_at': datetime.fromisoformat(values['retrieved_at']),
    }
  )


def _search_row(record: SearchRecord) -> tuple[Any, ...]:
  return (
    record.debate_id,
    record.query,
    record.query_hash,
    record.scope,
    record.agent_id,
    record.provider,
    record.status,
    record.result_count,
    record.dropped_count,
    json.dumps(list(record.source_ids)),
    record.cost_call_id,
    record.error,
    record.created_at.isoformat(),
  )


def _search(row: Any) -> SearchRecord:
  values = dict(zip(_SEARCH_FIELDS, row, strict=True))
  return SearchRecord.model_validate(
    {
      **values,
      'source_ids': tuple(json.loads(values['source_ids'])),
      'created_at': datetime.fromisoformat(values['created_at']),
    }
  )
