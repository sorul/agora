"""Ports of the knowledge feature, implemented by outbound adapters.

Embedding and vector search are CPU/disk bound and synchronous; async
services call them through `asyncio.to_thread`.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from agora.knowledge.models import (
  Chunk,
  Document,
  ExtractedDocument,
  RetrievalFilters,
  RetrievalLogEntry,
  RetrievedPassage,
)


class TextExtractor(Protocol):
  """Turns raw document bytes into normalized segments.

  It receives bytes, never a path, so it cannot modify the source. Raises
  an `ExtractionError` subclass on failure.
  """

  def extract(self, data: bytes, filename: str) -> ExtractedDocument: ...


class DocumentRepository(Protocol):
  """Persistence of document metadata (the source of truth)."""

  async def save(self, document: Document) -> None:
    """Insert the document, or replace the ingestion fields of the stored
    one with the same id (its metadata is kept)."""
    ...

  async def update_metadata(
    self,
    document_id: str,
    values: Mapping[str, Any],
    *,
    updated_at: datetime,
  ) -> Document | None:
    """Set the given metadata fields (`None` clears) and
    `metadata_updated_at`; the updated document, or `None` if missing."""
    ...

  async def get(self, document_id: str) -> Document | None: ...

  async def find_by_hash(self, content_hash: str) -> list[Document]:
    """Documents with these exact bytes, ordered by filename."""
    ...

  async def list_documents(self) -> list[Document]:
    """All documents ordered by filename."""
    ...

  async def delete(self, document_id: str) -> None:
    """Remove the row; raises `DocumentNotFoundError` when missing."""
    ...

  async def mark_stale_except(self, space_id: str) -> int:
    """Mark `indexed` documents of other embedding spaces as `stale`;
    returns how many changed."""
    ...


class Embedder(Protocol):
  """Local text embedder bound to one embedding space."""

  @property
  def space_id(self) -> str: ...

  @property
  def dimension(self) -> int: ...

  def embed_passages(self, texts: Sequence[str]) -> list[list[float]]: ...

  def embed_query(self, text: str) -> list[float]: ...


class VectorIndex(Protocol):
  """Vector store for the chunks of one embedding space."""

  @property
  def space_id(self) -> str: ...

  def upsert(
    self,
    document: Document,
    chunks: Sequence[Chunk],
    vectors: Sequence[Sequence[float]],
  ) -> None:
    """Store chunks with their vectors and the document's metadata."""
    ...

  def delete_document(self, document_id: str) -> None: ...

  def search(
    self,
    vector: Sequence[float],
    *,
    limit: int,
    filters: RetrievalFilters | None = None,
  ) -> list[RetrievedPassage]:
    """Best matches first."""
    ...

  def get_chunk(self, chunk_id: str) -> Chunk | None:
    """The stored chunk with this id, or `None`."""
    ...

  def count(self, document_id: str | None = None) -> int: ...


@runtime_checkable
class VersionedIndex(Protocol):
  """A vector index that counts its writes (optional capability).

  `version` grows on every upsert or delete, so a retrieval cache keyed
  by it is invalidated whenever the document set changes. An index
  without it is treated as never changing.
  """

  @property
  def version(self) -> int: ...


class RetrievalLogRepository(Protocol):
  """Append-only retrieval diagnostics of debates."""

  async def append(self, entry: RetrievalLogEntry) -> None:
    """Raises `DebateNotFoundError` when the debate does not exist."""
    ...

  async def list_for_debate(self, debate_id: str) -> list[RetrievalLogEntry]:
    """Entries in insertion order."""
    ...
