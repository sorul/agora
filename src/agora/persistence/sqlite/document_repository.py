"""SQLite implementation of the `DocumentRepository` port."""

import sqlite3
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

import aiosqlite

from agora.knowledge.errors import DocumentNotFoundError
from agora.knowledge.models import (
  Document,
  DocumentFormat,
  DocumentStatus,
  IngestionErrorCode,
)
from agora.shared.types import utc_now

_INGESTION_COLUMNS = (
  'id, filename, party_id, source_type, format, content_hash, status, '
  'error_code, error_message, page_count, chunk_count, embedding_space, '
  'ingested_at, updated_at'
)
_METADATA_FIELDS = (
  'publication_date',
  'effective_date',
  'document_version',
  'source_title',
)
_ORIGIN_COLUMNS = 'origin, origin_url, origin_ref'
_COLUMNS = (
  f'{_INGESTION_COLUMNS}, {", ".join(_METADATA_FIELDS)}, metadata_updated_at,'
  f' {_ORIGIN_COLUMNS}'
)
# Re-saving a document (ingest, reindex, failure) never touches its
# metadata: only `update_metadata` writes those columns of a stored row.
# The origin columns are written only when the row is first inserted.
_UPDATES = ', '.join(
  f'{column} = excluded.{column}'
  for column in _INGESTION_COLUMNS.replace(' ', '').split(',')[1:]
)


class SqliteDocumentRepository:
  """Stores document metadata; the row is the source of truth for status."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def save(self, document: Document) -> None:
    try:
      await self._conn.execute(
        f'INSERT INTO documents ({_COLUMNS})'
        f' VALUES ({", ".join("?" * 22)})'
        f' ON CONFLICT (id) DO UPDATE SET {_UPDATES}',
        (
          document.id,
          document.filename,
          document.party_id,
          document.source_type,
          document.format.value,
          document.content_hash,
          document.status.value,
          None if document.error_code is None else document.error_code.value,
          document.error_message,
          document.page_count,
          document.chunk_count,
          document.embedding_space,
          document.ingested_at.isoformat(),
          document.updated_at.isoformat(),
          _iso_date(document.publication_date),
          _iso_date(document.effective_date),
          document.document_version,
          document.source_title,
          _iso(document.metadata_updated_at),
          document.origin,
          document.origin_url,
          document.origin_ref,
        ),
      )
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()

  async def update_metadata(
    self,
    document_id: str,
    values: Mapping[str, Any],
    *,
    updated_at: datetime,
  ) -> Document | None:
    unknown = set(values) - set(_METADATA_FIELDS)
    if unknown:
      raise ValueError(f'not metadata fields: {sorted(unknown)}')
    fields = [f for f in _METADATA_FIELDS if f in values]
    assignments = ', '.join(f'{f} = ?' for f in fields)
    params = [_metadata_value(values[f]) for f in fields]
    try:
      await self._conn.execute(
        f'UPDATE documents SET {assignments}'
        f'{", " if fields else ""}metadata_updated_at = ? WHERE id = ?',
        (*params, updated_at.isoformat(), document_id),
      )
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()
    return await self.get(document_id)

  async def get(self, document_id: str) -> Document | None:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM documents WHERE id = ?', (document_id,)
    ) as cursor:
      row = await cursor.fetchone()
    return None if row is None else _to_document(row)

  async def find_by_hash(self, content_hash: str) -> list[Document]:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM documents WHERE content_hash = ?'
      ' ORDER BY filename, id',
      (content_hash,),
    ) as cursor:
      rows = await cursor.fetchall()
    return [_to_document(row) for row in rows]

  async def find_by_origin_ref(self, origin_ref: str) -> Document | None:
    """The document promoted from `origin_ref` (`<debate>/<source>`)."""
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM documents WHERE origin_ref = ?'
      ' ORDER BY ingested_at, id LIMIT 1',
      (origin_ref,),
    ) as cursor:
      row = await cursor.fetchone()
    return None if row is None else _to_document(row)

  async def list_documents(self) -> list[Document]:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM documents ORDER BY filename, id'
    ) as cursor:
      rows = await cursor.fetchall()
    return [_to_document(row) for row in rows]

  async def delete(self, document_id: str) -> None:
    cursor = await self._conn.execute(
      'DELETE FROM documents WHERE id = ?', (document_id,)
    )
    await self._conn.commit()
    if cursor.rowcount == 0:
      raise DocumentNotFoundError(document_id)

  async def mark_stale_except(self, space_id: str) -> int:
    cursor = await self._conn.execute(
      'UPDATE documents SET status = ?, updated_at = ?'
      ' WHERE status = ? AND embedding_space IS NOT ?',
      (
        DocumentStatus.STALE.value,
        utc_now().isoformat(),
        DocumentStatus.INDEXED.value,
        space_id,
      ),
    )
    await self._conn.commit()
    return cursor.rowcount


def _to_document(row: sqlite3.Row | tuple[Any, ...]) -> Document:
  return Document(
    id=row[0],
    filename=row[1],
    party_id=row[2],
    source_type=row[3],
    format=DocumentFormat(row[4]),
    content_hash=row[5],
    status=DocumentStatus(row[6]),
    error_code=None if row[7] is None else IngestionErrorCode(row[7]),
    error_message=row[8],
    page_count=row[9],
    chunk_count=row[10],
    embedding_space=row[11],
    ingested_at=datetime.fromisoformat(row[12]),
    updated_at=datetime.fromisoformat(row[13]),
    publication_date=row[14],
    effective_date=row[15],
    document_version=row[16],
    source_title=row[17],
    metadata_updated_at=(
      None if row[18] is None else datetime.fromisoformat(row[18])
    ),
    origin=row[19],
    origin_url=row[20],
    origin_ref=row[21],
  )


def _iso(value: datetime | None) -> str | None:
  return None if value is None else value.isoformat()


def _iso_date(value: date | None) -> str | None:
  return None if value is None else value.isoformat()


def _metadata_value(value: Any) -> str | None:
  if value is None or isinstance(value, str):
    return value
  if isinstance(value, date):
    return value.isoformat()
  raise TypeError(f'unsupported metadata value: {type(value).__name__}')
