from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
  # Hashing embedder: no test ever loads or downloads a real model. The
  # historical suite runs on the fictional catalog; `real_settings` covers
  # the production catalog.
  return Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    fake_stream_delay_seconds=0.0,
    embedding_backend='hashing',
    retrieval_min_score=0.05,
    persona_catalog='fictional',
  )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
  with TestClient(create_app(settings)) as test_client:
    yield test_client


@pytest.fixture
def real_settings(settings: Settings) -> Settings:
  return settings.model_copy(update={'persona_catalog': 'real'})


@pytest.fixture
def real_client(real_settings: Settings) -> Iterator[TestClient]:
  with TestClient(create_app(real_settings)) as test_client:
    yield test_client
