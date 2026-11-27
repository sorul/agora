"""Document ingestion: dedupe, managed copies, extraction and indexing.

The SQLite row is the source of truth. Index writes follow the order
delete old points -> upsert new points -> commit the row, so a crash
between steps leaves at worst a row that disagrees with the index in the
safe direction (missing points, fixed by a reindex), never orphans that
the row does not account for after a failure: when a new version fails,
the previous points are removed too and the row becomes `failed`, so the
index always matches what the row says is searchable.

Documents indexed in a previous embedding space keep their points in that
space's collection; it is never searched again once the space changes.
"""

import asyncio
import contextlib
import logging
import os
import shutil
import stat
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path, PurePath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from agora.knowledge.chunking import chunk_segments
from agora.knowledge.errors import (
  DocumentNotFoundError,
  DocumentTooLargeError,
  DuplicateDocumentError,
  ExtractionError,
  ManagedCopyMissingError,
)
from agora.knowledge.extraction.detect import format_for_filename
from agora.knowledge.metadata import metadata_changes
from agora.knowledge.models import (
  Document,
  DocumentOrigin,
  DocumentStatus,
  IngestionErrorCode,
  SourceType,
  content_hash,
  document_id_for,
)
from agora.knowledge.ports import (
  DocumentRepository,
  Embedder,
  TextExtractor,
  VectorIndex,
)
from agora.shared.types import utc_now

logger = logging.getLogger(__name__)

IngestionAction = Literal['created', 'updated', 'unchanged', 'failed']

ERROR_MESSAGES: dict[IngestionErrorCode, str] = {
  IngestionErrorCode.EMPTY: 'El documento está vacío o no contiene texto.',
  IngestionErrorCode.CORRUPTED: (
    'El archivo está dañado o no corresponde a su formato.'
  ),
  IngestionErrorCode.UNSUPPORTED: (
    'Formato no admitido. Usa PDF, TXT, Markdown o DOCX.'
  ),
  IngestionErrorCode.SCANNED: (
    'El PDF no tiene texto seleccionable (parece escaneado) y el OCR no '
    'está disponible.'
  ),
  IngestionErrorCode.TOO_LARGE: (
    'El documento supera el tamaño máximo permitido.'
  ),
  IngestionErrorCode.EMBEDDING_FAILED: (
    'No se pudieron calcular los embeddings del documento.'
  ),
  IngestionErrorCode.INDEX_FAILED: (
    'No se pudo guardar el documento en el índice vectorial.'
  ),
}
"""Spanish user-facing message persisted with each failure code."""


class IngestionOutcome(BaseModel):
  """The stored document and what the operation did to it."""

  model_config = ConfigDict(frozen=True)

  document: Document
  action: IngestionAction


class _IndexingError(Exception):
  def __init__(self, code: IngestionErrorCode) -> None:
    super().__init__(code.value)
    self.code = code


class IngestionService:
  """Ingests, reindexes and removes documents; mutations are serialized.

  It only ever receives bytes, so the caller's original file is never
  opened, let alone modified.
  """

  def __init__(
    self,
    repo: DocumentRepository,
    extractor: TextExtractor,
    embedder: Embedder,
    index: VectorIndex,
    documents_dir: Path,
    *,
    chunk_size: int,
    chunk_overlap: int,
    max_bytes: int,
    clock: Callable[[], datetime] = utc_now,
  ) -> None:
    if index.space_id != embedder.space_id:
      raise ValueError('the index and the embedder use different spaces')
    self._repo = repo
    self._extractor = extractor
    self._embedder = embedder
    self._index = index
    self._documents_dir = documents_dir
    self._chunk_size = chunk_size
    self._chunk_overlap = chunk_overlap
    self._max_bytes = max_bytes
    self._clock = clock
    self._lock = asyncio.Lock()

  @property
  def space_id(self) -> str:
    return self._embedder.space_id

  async def ingest(
    self,
    data: bytes,
    filename: str,
    *,
    party_id: str | None,
    source_type: SourceType,
    metadata: Mapping[str, Any] | None = None,
    origin: DocumentOrigin = 'upload',
    origin_url: str | None = None,
    origin_ref: str | None = None,
  ) -> IngestionOutcome:
    """Store and index a document.

    `origin`, `origin_url` and `origin_ref` are recorded when the row is
    first inserted (a re-save keeps what is stored).

    `metadata` holds validated temporal fields to set (see
    `agora.knowledge.metadata.parse_metadata`); stored metadata is kept
    otherwise. On an `unchanged` upload they are applied as a metadata
    edit without re-embedding.

    Raises `DocumentTooLargeError` or `UnsupportedFormatError` before
    anything is stored, and `DuplicateDocumentError` when the same bytes
    already exist under another identity. Extraction, embedding and index
    failures return a persisted `failed` document instead.
    """
    if len(data) > self._max_bytes:
      raise DocumentTooLargeError(f'{filename} exceeds {self._max_bytes} bytes')
    document_format = format_for_filename(filename)
    document_id = document_id_for(filename, party_id)
    digest = content_hash(data)
    async with self._lock:
      duplicates = [
        document
        for document in await self._repo.find_by_hash(digest)
        if document.id != document_id
        and document.status in (DocumentStatus.INDEXED, DocumentStatus.STALE)
      ]
      if duplicates:
        raise DuplicateDocumentError(duplicates[0].id)
      existing = await self._repo.get(document_id)
      if (
        existing is not None
        and existing.content_hash == digest
        and existing.source_type == source_type
        and self._is_current(existing)
      ):
        changes = metadata_changes(existing, metadata or {})
        if changes:
          existing = await self._set_metadata(document_id, changes)
        return IngestionOutcome(document=existing, action='unchanged')
      now = self._clock()
      base = Document(
        id=document_id,
        filename=filename,
        party_id=party_id,
        source_type=source_type,
        format=document_format,
        content_hash=digest,
        status=DocumentStatus.PENDING,
        ingested_at=now if existing is None else existing.ingested_at,
        updated_at=now,
        origin=origin if existing is None else existing.origin,
        origin_url=origin_url if existing is None else existing.origin_url,
        origin_ref=origin_ref if existing is None else existing.origin_ref,
      )
      await asyncio.to_thread(self._store_copy, base, data)
      document = await self._process(base, data)
      await asyncio.to_thread(self._prune_copies, document)
      if metadata:
        document = await self._set_metadata(document_id, metadata)
      else:
        # The row keeps the metadata stored before this upload.
        document = await self._reload(document)
      return IngestionOutcome(
        document=document,
        action=_action(document, created=existing is None),
      )

  async def reindex(
    self, document_id: str, *, force: bool = False
  ) -> IngestionOutcome:
    """Re-embed a document from its managed copy.

    Skipped (`unchanged`) when already indexed in the active space unless
    `force`; stale and failed documents are always processed.
    """
    async with self._lock:
      existing = await self._repo.get(document_id)
      if existing is None:
        raise DocumentNotFoundError(document_id)
      if not force and self._is_current(existing):
        return IngestionOutcome(document=existing, action='unchanged')
      path = self._copy_path(existing)
      try:
        data = await asyncio.to_thread(path.read_bytes)
      except FileNotFoundError:
        raise ManagedCopyMissingError(document_id) from None
      base = existing.model_copy(
        update={'status': DocumentStatus.PENDING, 'updated_at': self._clock()}
      )
      document = await self._process(base, data)
      return IngestionOutcome(
        document=document, action=_action(document, created=False)
      )

  async def remove(self, document_id: str) -> None:
    """Delete points, then the row, then the managed copy."""
    async with self._lock:
      if await self._repo.get(document_id) is None:
        raise DocumentNotFoundError(document_id)
      await asyncio.to_thread(self._index.delete_document, document_id)
      await self._repo.delete(document_id)
      await asyncio.to_thread(self._remove_copies, document_id)

  async def reconcile_embedding_space(self) -> int:
    """Mark documents of other embedding spaces as stale (at startup)."""
    async with self._lock:
      return await self._repo.mark_stale_except(self._embedder.space_id)

  async def _set_metadata(
    self, document_id: str, values: Mapping[str, Any]
  ) -> Document:
    updated = await self._repo.update_metadata(
      document_id, values, updated_at=self._clock()
    )
    if updated is None:
      raise DocumentNotFoundError(document_id)
    return updated

  async def _reload(self, document: Document) -> Document:
    stored = await self._repo.get(document.id)
    return document if stored is None else stored

  def _is_current(self, document: Document) -> bool:
    return (
      document.status is DocumentStatus.INDEXED
      and document.embedding_space == self._embedder.space_id
    )

  async def _process(self, base: Document, data: bytes) -> Document:
    try:
      document = await asyncio.to_thread(self._index_sync, base, data)
    except ExtractionError as error:
      document = await self._fail(base, error.code)
    except _IndexingError as error:
      document = await self._fail(base, error.code)
    await self._repo.save(document)
    return document

  def _index_sync(self, base: Document, data: bytes) -> Document:
    extracted = self._extractor.extract(data, base.filename)
    chunks = chunk_segments(
      base.id,
      extracted.segments,
      size=self._chunk_size,
      overlap=self._chunk_overlap,
    )
    document = base.model_copy(
      update={
        'format': extracted.format,
        'status': DocumentStatus.INDEXED,
        'error_code': None,
        'error_message': None,
        'page_count': extracted.page_count,
        'chunk_count': len(chunks),
        'embedding_space': self._embedder.space_id,
      }
    )
    try:
      vectors = self._embedder.embed_passages([c.text for c in chunks])
    except Exception as error:
      logger.exception('embedding failed for %s', base.id)
      raise _IndexingError(IngestionErrorCode.EMBEDDING_FAILED) from error
    try:
      self._index.delete_document(base.id)
      self._index.upsert(document, chunks, vectors)
    except Exception as error:
      logger.exception('indexing failed for %s', base.id)
      raise _IndexingError(IngestionErrorCode.INDEX_FAILED) from error
    return document

  async def _fail(self, base: Document, code: IngestionErrorCode) -> Document:
    # The row becomes `failed`, so no points of any version may remain.
    try:
      await asyncio.to_thread(self._index.delete_document, base.id)
    except Exception:
      logger.exception('could not clear points of failed %s', base.id)
    return base.model_copy(
      update={
        'status': DocumentStatus.FAILED,
        'error_code': code,
        'error_message': ERROR_MESSAGES[code],
        'page_count': None,
        'chunk_count': 0,
        'embedding_space': None,
      }
    )

  def _copy_path(self, document: Document) -> Path:
    suffix = PurePath(document.filename).suffix.lower()
    return (
      self._documents_dir / document.id / f'{document.content_hash}{suffix}'
    )

  def _store_copy(self, document: Document, data: bytes) -> None:
    target = self._copy_path(document)
    if target.exists():
      return
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + '.partial')
    partial.write_bytes(data)
    os.chmod(partial, 0o444)
    os.replace(partial, target)

  def _prune_copies(self, document: Document) -> None:
    keep = self._copy_path(document)
    for path in keep.parent.iterdir():
      if path != keep:
        _make_writable(path)
        path.unlink(missing_ok=True)

  def _remove_copies(self, document_id: str) -> None:
    directory = self._documents_dir / document_id
    if directory.exists():
      shutil.rmtree(directory, onexc=_retry_writable)


def _action(document: Document, *, created: bool) -> IngestionAction:
  if document.status is DocumentStatus.FAILED:
    return 'failed'
  return 'created' if created else 'updated'


def _make_writable(path: Path) -> None:
  with contextlib.suppress(OSError):
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)


def _retry_writable(
  function: Callable[[str], object], path: str, _: BaseException
) -> None:
  # Read-only copies cannot be deleted on Windows until made writable.
  _make_writable(Path(path))
  function(path)
