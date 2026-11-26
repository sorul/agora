"""Guards that no default test run can reach an external service."""

import socket
from pathlib import Path

import pytest

from agora.config import Settings
from agora.knowledge.embeddings import (
  SentenceTransformerEmbedder,
  build_embedder,
)
from agora.knowledge.errors import ExternalSourceDisabledError
from agora.knowledge.policy import LOCAL_SOURCE_POLICY
from agora.search.disabled import DisabledSearchProvider
from agora.search.service import build_search_provider
from tests.conftest import MODEL_TESTS_ENABLED, ExternalCallError

offline_only = pytest.mark.skipif(
  MODEL_TESTS_ENABLED, reason='the guard is lifted for the gated model tests'
)


def test_api_fixture_uses_only_local_test_backends(settings: Settings) -> None:
  assert settings.llm_backend == 'fake'
  assert settings.embedding_backend == 'hashing'
  assert settings.search_provider == 'none'


def test_defaults_are_offline_capable() -> None:
  settings = Settings(_env_file=None)

  assert settings.llm_backend == 'fake'
  assert settings.search_provider == 'none'


@offline_only
def test_real_model_is_never_loaded_in_default_runs(tmp_path: Path) -> None:
  # The production default backend builds the real adapter lazily; the
  # suite-wide guard turns any attempt to load it into a failure.
  embedder = build_embedder(Settings(_env_file=None, data_dir=tmp_path))
  assert isinstance(embedder, SentenceTransformerEmbedder)

  with pytest.raises(ExternalCallError, match='real embedding model'):
    embedder.embed_query('vivienda')


@offline_only
def test_non_loopback_connections_are_refused() -> None:
  with (
    socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
    pytest.raises(ExternalCallError),
  ):
    sock.connect(('203.0.113.1', 443))


def test_policy_rejects_web_search() -> None:
  provider = build_search_provider(Settings(_env_file=None))
  assert isinstance(provider, DisabledSearchProvider)
  with pytest.raises(ExternalSourceDisabledError):
    LOCAL_SOURCE_POLICY.require_source('web')
