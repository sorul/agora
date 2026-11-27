"""Lazily built local knowledge stack shared by the API and debates.

`KnowledgeRuntime` owns the embedder, the Qdrant local-mode client, the
vector index and the ingestion and retrieval services. Nothing is built
at construction: the first call that needs the stack builds it under an
`asyncio.Lock`, so app startup and plain metadata reads never load (or
download) the embedding model. A failed build is not cached; the next
call tries again.

The document repository is injected and shares the application's SQLite
connection. That connection commits per repository method, so each
repository *write* runs under the application's database write lock
(`LockedDocumentRepository`). The lock is held only for the SQLite
statement and its commit, never while extracting or embedding, so an
upload does not block debate creation. The ingestion service's own lock
still serializes ingest, reindex and remove against each other.
"""

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient

from agora.config import Settings
from agora.knowledge.embeddings import build_embedder
from agora.knowledge.errors import KnowledgeUnavailableError
from agora.knowledge.ingestion import IngestionOutcome, IngestionService
from agora.knowledge.models import (
  Chunk,
  Document,
  DocumentOrigin,
  SourceType,
)
from agora.knowledge.policy import (
  build_ingestion_service,
  build_retrieval_service,
)
from agora.knowledge.ports import DocumentRepository, Embedder
from agora.knowledge.qdrant_index import QdrantVectorIndex, open_qdrant_client
from agora.knowledge.retrieval import RetrievalService
from agora.shared.types import utc_now

logger = logging.getLogger(__name__)


class LockedDocumentRepository:
  """A `DocumentRepository` whose writes each hold `write_lock`.

  Reads go straight to the inner repository: they never commit or roll
  back, so they cannot disturb another writer on the shared connection.
  """

  def __init__(self, inner: DocumentRepository, write_lock: asyncio.Lock):
    self._inner = inner
    self._write_lock = write_lock

  async def save(self, document: Document) -> None:
    async with self._write_lock:
      await self._inner.save(document)

  async def update_metadata(
    self,
    document_id: str,
    values: Mapping[str, Any],
    *,
    updated_at: datetime,
  ) -> Document | None:
    async with self._write_lock:
      return await self._inner.update_metadata(
        document_id, values, updated_at=updated_at
      )

  async def get(self, document_id: str) -> Document | None:
    return await self._inner.get(document_id)

  async def find_by_hash(self, content_hash: str) -> list[Document]:
    return await self._inner.find_by_hash(content_hash)

  async def list_documents(self) -> list[Document]:
    return await self._inner.list_documents()

  async def delete(self, document_id: str) -> None:
    async with self._write_lock:
      await self._inner.delete(document_id)

  async def mark_stale_except(self, space_id: str) -> int:
    async with self._write_lock:
      return await self._inner.mark_stale_except(space_id)


@dataclass(frozen=True)
class _Stack:
  client: QdrantClient
  index: QdrantVectorIndex
  ingestion: IngestionService
  retrieval: RetrievalService


class KnowledgeRuntime:
  """Builds the knowledge stack on first use and closes it on shutdown."""

  def __init__(
    self,
    settings: Settings,
    repo: DocumentRepository,
    write_lock: asyncio.Lock,
    *,
    embedder_factory: Callable[[Settings], Embedder] | None = None,
    client_factory: Callable[[Path], QdrantClient] | None = None,
  ) -> None:
    self._settings = settings
    self._repo = LockedDocumentRepository(repo, write_lock)
    self._embedder_factory = embedder_factory
    self._client_factory = client_factory
    self._init_lock = asyncio.Lock()
    self._stack: _Stack | None = None
    self._closed = False

  @property
  def settings(self) -> Settings:
    return self._settings

  @property
  def initialized(self) -> bool:
    return self._stack is not None

  async def retrieval(self) -> RetrievalService:
    """The retrieval service of the active embedding space."""
    return (await self._ensure()).retrieval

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
    stack = await self._ensure()
    return await stack.ingestion.ingest(
      data,
      filename,
      party_id=party_id,
      source_type=source_type,
      metadata=metadata,
      origin=origin,
      origin_url=origin_url,
      origin_ref=origin_ref,
    )

  async def update_metadata(
    self, document_id: str, values: Mapping[str, Any]
  ) -> Document | None:
    """Edit a document's temporal metadata (validated `values`).

    Only the SQLite row changes: the stack is not built, nothing is
    re-embedded and the vector index is never touched, so ids, chunks
    and earlier citations stay valid. `None` when the document is
    missing."""
    return await self._repo.update_metadata(
      document_id, values, updated_at=utc_now()
    )

  async def reindex(
    self, document_id: str, *, force: bool = False
  ) -> IngestionOutcome:
    stack = await self._ensure()
    return await stack.ingestion.reindex(document_id, force=force)

  async def remove(self, document_id: str) -> None:
    stack = await self._ensure()
    await stack.ingestion.remove(document_id)

  async def get_chunk(self, chunk_id: str) -> Chunk | None:
    """A chunk of the active embedding space, or `None`."""
    stack = await self._ensure()
    return await asyncio.to_thread(stack.index.get_chunk, chunk_id)

  async def close(self) -> None:
    """Release the Qdrant directory lock; later calls fail."""
    async with self._init_lock:
      self._closed = True
      stack, self._stack = self._stack, None
      if stack is not None:
        stack.client.close()

  async def _ensure(self) -> _Stack:
    if self._stack is not None:
      return self._stack
    async with self._init_lock:
      if self._closed:
        raise KnowledgeUnavailableError('the knowledge runtime is closed')
      if self._stack is None:
        self._stack = await self._build()
      return self._stack

  async def _build(self) -> _Stack:
    client: QdrantClient | None = None
    try:
      embedder = (self._embedder_factory or build_embedder)(self._settings)
      client = await asyncio.to_thread(
        self._client_factory or open_qdrant_client, self._settings.qdrant_path
      )
      # Reading the space or dimension may load the model: off the loop.
      index = await asyncio.to_thread(_open_index, client, embedder)
      ingestion = build_ingestion_service(
        self._settings, self._repo, embedder, index
      )
      retrieval = build_retrieval_service(self._settings, embedder, index)
      stale = await ingestion.reconcile_embedding_space()
    except Exception as error:
      logger.exception('could not initialize the knowledge runtime')
      if client is not None:
        client.close()
      raise KnowledgeUnavailableError(str(error)) from error
    if stale:
      logger.info(
        '%d documents marked stale for space %s', stale, index.space_id
      )
    return _Stack(client, index, ingestion, retrieval)


def _open_index(client: QdrantClient, embedder: Embedder) -> QdrantVectorIndex:
  return QdrantVectorIndex(client, embedder.space_id, embedder.dimension)
