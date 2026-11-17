"""Fixtures wiring the real local stack: SQLite, Qdrant local mode and the
deterministic hashing embedder, all under `tmp_path`."""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import aiosqlite
import pytest
from qdrant_client import QdrantClient

from agora.knowledge.embeddings import HashingEmbedder
from agora.knowledge.extraction import LocalTextExtractor
from agora.knowledge.ingestion import IngestionService
from agora.knowledge.ports import Embedder
from agora.knowledge.qdrant_index import QdrantVectorIndex, open_qdrant_client
from agora.knowledge.retrieval import RetrievalService
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)


class CountingEmbedder:
  """Wraps an embedder and counts how many texts it embedded."""

  def __init__(self, inner: Embedder) -> None:
    self._inner = inner
    self.passages = 0
    self.queries = 0

  @property
  def space_id(self) -> str:
    return self._inner.space_id

  @property
  def dimension(self) -> int:
    return self._inner.dimension

  def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
    self.passages += len(texts)
    return self._inner.embed_passages(texts)

  def embed_query(self, text: str) -> list[float]:
    self.queries += 1
    return self._inner.embed_query(text)


@dataclass
class Stack:
  conn: aiosqlite.Connection
  client: QdrantClient
  repo: SqliteDocumentRepository
  embedder: CountingEmbedder
  index: QdrantVectorIndex
  ingestion: IngestionService
  retrieval: RetrievalService

  async def close(self) -> None:
    self.client.close()
    await self.conn.close()


async def open_stack(
  root: Path, *, dimension: int = 256, min_score: float = 0.05
) -> Stack:
  conn = await open_database(root / 'agora.db')
  await apply_migrations(conn)
  client = open_qdrant_client(root / 'qdrant')
  repo = SqliteDocumentRepository(conn)
  embedder = CountingEmbedder(HashingEmbedder(dimension))
  index = QdrantVectorIndex(client, embedder.space_id, embedder.dimension)
  ingestion = IngestionService(
    repo,
    LocalTextExtractor(),
    embedder,
    index,
    root / 'documents',
    chunk_size=300,
    chunk_overlap=50,
    max_bytes=1_000_000,
  )
  retrieval = RetrievalService(
    embedder, index, top_k=6, min_score=min_score, max_context_chars=1200
  )
  return Stack(conn, client, repo, embedder, index, ingestion, retrieval)


@pytest.fixture
async def stack(tmp_path: Path) -> AsyncIterator[Stack]:
  opened = await open_stack(tmp_path)
  try:
    yield opened
  finally:
    await opened.close()
