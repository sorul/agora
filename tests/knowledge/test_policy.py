from collections.abc import Sequence
from pathlib import Path

import pytest

from agora.config import Settings
from agora.knowledge.embeddings import HashingEmbedder
from agora.knowledge.errors import ExternalSourceDisabledError
from agora.knowledge.policy import (
  LOCAL_SOURCE_POLICY,
  build_ingestion_service,
  build_retrieval_service,
)
from tests.knowledge.conftest import Stack


class _RemoteEmbedder:
  space_id = 'hashing-256'
  dimension = 256

  def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
    raise AssertionError('must never be called')

  def embed_query(self, text: str) -> list[float]:
    raise AssertionError('must never be called')


def test_web_search_is_disabled() -> None:
  assert LOCAL_SOURCE_POLICY.web_search_enabled is False
  for source in ('web', 'internet', 'tavily'):
    with pytest.raises(ExternalSourceDisabledError):
      LOCAL_SOURCE_POLICY.require_source(source)
  LOCAL_SOURCE_POLICY.require_source('local')


def test_factories_refuse_non_local_adapters(
  stack: Stack, tmp_path: Path
) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path)

  with pytest.raises(ExternalSourceDisabledError):
    build_retrieval_service(settings, _RemoteEmbedder(), stack.index)
  with pytest.raises(ExternalSourceDisabledError):
    build_ingestion_service(
      settings, stack.repo, _RemoteEmbedder(), stack.index
    )
  # The counting wrapper is not a known local adapter either.
  with pytest.raises(ExternalSourceDisabledError):
    build_retrieval_service(settings, stack.embedder, stack.index)


def test_factories_build_services_from_settings(
  stack: Stack, tmp_path: Path
) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path)
  embedder = HashingEmbedder(stack.embedder.dimension)

  retrieval = build_retrieval_service(settings, embedder, stack.index)
  ingestion = build_ingestion_service(
    settings, stack.repo, embedder, stack.index
  )

  assert retrieval is not None
  assert ingestion.space_id == stack.index.space_id
