"""Local embedding adapters. No remote embedding provider exists."""

from agora.config import Settings
from agora.knowledge.embeddings.hashing import HashingEmbedder
from agora.knowledge.embeddings.sentence_transformer import (
  SentenceTransformerEmbedder,
)
from agora.knowledge.embeddings.space import embedding_space_id
from agora.knowledge.ports import Embedder

__all__ = [
  'HashingEmbedder',
  'SentenceTransformerEmbedder',
  'build_embedder',
  'embedding_space_id',
]


def build_embedder(settings: Settings) -> Embedder:
  """The configured local embedder; the model is not loaded yet."""
  if settings.embedding_backend == 'hashing':
    return HashingEmbedder(settings.hashing_embedding_dimension)
  if settings.embedding_backend == 'sentence_transformers':
    return SentenceTransformerEmbedder(
      settings.embedding_model,
      cache_folder=settings.models_dir,
      local_files_only=settings.embedding_local_files_only,
      device=settings.embedding_device,
      batch_size=settings.embedding_batch_size,
    )
  raise ValueError(f'unknown embedding backend {settings.embedding_backend}')
