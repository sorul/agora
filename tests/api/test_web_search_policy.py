"""Web search switches (D5): the global capability comes from `.env`
(`AGORA_SEARCH_PROVIDER`); each debate opts in with
`config.web_search_enabled`, accepted only when the capability is on."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from agora.api.app import create_app
from agora.api.routes.debates import WEB_SEARCH_UNAVAILABLE
from agora.config import Settings
from agora.search.disabled import DisabledSearchProvider
from agora.search.fake import FakeSearchProvider
from agora.settings_store.registry import REGISTRY
from tests.api.helpers import PARTY_IDS, ensure_indexed_document

SECRET = 'pplx-clave-que-nunca-se-muestra'


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
  return Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    embedding_backend='hashing',
    retrieval_min_score=0.05,
    **overrides,
  )


@pytest.fixture
def fake_client(tmp_path: Path) -> Iterator[TestClient]:
  settings = _settings(
    tmp_path, search_provider='fake', search_api_key=SecretStr(SECRET)
  )
  with TestClient(create_app(settings)) as test_client:
    yield test_client


def _create(client: TestClient, **config: Any) -> Any:
  ensure_indexed_document(client)
  return client.post(
    '/api/debates',
    json={'question': 'Paro', 'party_ids': PARTY_IDS[:2], 'config': config},
  )


def test_web_search_is_refused_while_the_capability_is_off(
  client: TestClient,
) -> None:
  response = _create(client, web_search_enabled=True)

  assert response.status_code == 422
  [error] = response.json()['detail']
  assert error['loc'] == ['body', 'config', 'web_search_enabled']
  assert error['msg'] == WEB_SEARCH_UNAVAILABLE
  assert 'búsqueda web' in error['msg'].lower()
  assert _create(client, web_search_enabled=False).status_code == 201


def test_defaults_say_whether_web_search_is_available(
  client: TestClient, fake_client: TestClient
) -> None:
  off = client.get('/api/debates/defaults').json()
  on = fake_client.get('/api/debates/defaults').json()

  assert off['web_search_available'] is False
  assert on['web_search_available'] is True
  assert off['web_search_enabled'] is on['web_search_enabled'] is False


def test_no_search_adapter_reaches_the_web_by_default(
  client: TestClient,
) -> None:
  state = cast(Any, client.app).state
  assert isinstance(state.search_provider, DisabledSearchProvider)


def test_web_search_is_accepted_with_the_fake_provider(
  fake_client: TestClient,
) -> None:
  response = _create(fake_client, web_search_enabled=True)

  assert response.status_code == 201, response.text
  assert response.json()['config']['web_search_enabled'] is True
  state = cast(Any, fake_client.app).state
  assert isinstance(state.search_provider, FakeSearchProvider)
  # Default stays off: a debate opts in explicitly.
  assert _create(fake_client).json()['config']['web_search_enabled'] is False


def test_the_search_api_key_never_reaches_the_api(
  fake_client: TestClient,
) -> None:
  for path in ('/api/settings', '/api/debates/defaults', '/api/health'):
    response = fake_client.get(path)
    assert SECRET not in response.text
    assert 'search_api_key' not in response.text


def test_search_limits_are_application_settings_but_not_the_provider() -> None:
  for key in (
    'search_max_per_debate',
    'search_max_per_intervention',
    'search_max_results',
    'search_max_excerpt_chars',
    'search_timeout_seconds',
  ):
    assert REGISTRY[key].requires_restart is True
  assert 'search_provider' not in REGISTRY
  assert 'search_api_key' not in REGISTRY
  assert 'search_fake_price_usd_per_request' not in REGISTRY


def test_search_logs_never_contain_the_key(
  fake_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
  _create(fake_client, web_search_enabled=True)

  assert SECRET not in caplog.text
