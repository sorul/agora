"""Source-access policy: only the local corpus is ever consulted.

Web search does not exist in this phase. Every factory that wires
retrieval goes through `LocalSourcePolicy`, which refuses any embedder or
index that is not one of the local adapters, so no request can fall back
to an external provider.
"""

from pathlib import Path
from typing import Literal, Protocol

from agora.config import Settings
from agora.knowledge.embeddings import (
  HashingEmbedder,
  SentenceTransformerEmbedder,
)
from agora.knowledge.errors import ExternalSourceDisabledError
from agora.knowledge.extraction import LocalTextExtractor
from agora.knowledge.ingestion import IngestionService
from agora.knowledge.ports import DocumentRepository, Embedder, VectorIndex
from agora.knowledge.qdrant_index import QdrantVectorIndex
from agora.knowledge.retrieval import RetrievalService

_LOCAL_EMBEDDERS = (HashingEmbedder, SentenceTransformerEmbedder)
_LOCAL_INDEXES = (QdrantVectorIndex,)


class SourcePolicy(Protocol):
  @property
  def web_search_enabled(self) -> bool: ...

  def assert_local_only(
    self, *, embedder: Embedder, index: VectorIndex
  ) -> None: ...

  def require_source(self, source: str) -> None: ...


class LocalSourcePolicy:
  """Allows only the local corpus; web search is hard-disabled."""

  @property
  def web_search_enabled(self) -> Literal[False]:
    return False

  def assert_local_only(
    self, *, embedder: Embedder, index: VectorIndex
  ) -> None:
    if not isinstance(embedder, _LOCAL_EMBEDDERS):
      raise ExternalSourceDisabledError(
        f'embedder {type(embedder).__name__} is not a local adapter'
      )
    if not isinstance(index, _LOCAL_INDEXES):
      raise ExternalSourceDisabledError(
        f'index {type(index).__name__} is not a local adapter'
      )

  def require_source(self, source: str) -> None:
    """Raise unless `source` is the local corpus (`'local'`)."""
    if source != 'local':
      raise ExternalSourceDisabledError(
        f'source {source!r} is disabled; only local documents are allowed'
      )


LOCAL_SOURCE_POLICY = LocalSourcePolicy()


def build_retrieval_service(
  settings: Settings,
  embedder: Embedder,
  index: VectorIndex,
  *,
  policy: SourcePolicy = LOCAL_SOURCE_POLICY,
) -> RetrievalService:
  policy.assert_local_only(embedder=embedder, index=index)
  return RetrievalService(
    embedder,
    index,
    top_k=settings.retrieval_top_k,
    min_score=settings.retrieval_min_score,
    max_context_chars=settings.retrieval_max_context_chars,
    own_party_share=settings.retrieval_own_party_share,
    candidate_multiplier=settings.retrieval_candidate_multiplier,
    lexical_weight=settings.retrieval_lexical_weight,
    filter_toc=settings.retrieval_filter_toc,
  )


def build_ingestion_service(
  settings: Settings,
  repo: DocumentRepository,
  embedder: Embedder,
  index: VectorIndex,
  *,
  documents_dir: Path | None = None,
  policy: SourcePolicy = LOCAL_SOURCE_POLICY,
) -> IngestionService:
  policy.assert_local_only(embedder=embedder, index=index)
  return IngestionService(
    repo,
    LocalTextExtractor(),
    embedder,
    index,
    documents_dir or settings.documents_dir,
    chunk_size=settings.chunk_size,
    chunk_overlap=settings.chunk_overlap,
    max_bytes=settings.max_upload_bytes,
  )
