"""SQLite implementation of the `DocumentRepository` port."""

import sqlite3
from datetime import datetime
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

_COLUMNS = (
  'id, filename, party_id, source_type, format, content_hash, status, '
  'error_code, error_message, page_count, chunk_count, embedding_space, '
  'ingested_at, updated_at'
)
_UPDATES = ', '.join(
  f'{column} = excluded.{column}'
  for column in _COLUMNS.replace(' ', '').split(',')[1:]
)


class SqliteDocumentRepository:
  """Stores document metadata; the row is the source of truth for status."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def save(self, document: Document) -> None:
    try:
      await self._conn.execute(
        f'INSERT INTO documents ({_COLUMNS})'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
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
        ),
      )
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()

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
  )
