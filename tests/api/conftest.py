from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
  return Settings(
    _env_file=None, data_dir=tmp_path / 'data', fake_stream_delay_seconds=0.0
  )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
  with TestClient(create_app(settings)) as test_client:
    yield test_client
