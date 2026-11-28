"""`GET /api/models` and the per-debate model validation on creation."""

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import PARTY_IDS, ensure_indexed_document

FLASH = 'gemini/gemini-flash-latest'


@pytest.fixture
def litellm_client(settings: Settings) -> Iterator[TestClient]:
  # Prices come from a settings override, so no provider lookup matters.
  priced = settings.model_copy(
    update={
      'llm_backend': 'litellm',
      'default_model': FLASH,
      'price_overrides_usd_per_1k_tokens': {
        FLASH: (Decimal('0.3'), Decimal('2.5'))
      },
    }
  )
  with TestClient(create_app(priced)) as test_client:
    yield test_client


def create(client: TestClient, **config: Any) -> Any:
  ensure_indexed_document(client)
  return client.post(
    '/api/debates',
    json={
      'question': 'Tema',
      'party_ids': PARTY_IDS[:2],
      'config': {
        'pause_after_each_intervention': False,
        **config,
      },
    },
  )


def test_fake_backend_lists_only_the_free_fake_model(
  client: TestClient,
) -> None:
  response = client.get('/api/models')

  assert response.status_code == 200
  assert response.json() == [
    {
      'id': 'fake/debate',
      'label': 'Simulado (sin coste)',
      'reasoning': False,
      'min_words': 20,
      'max_words': 2000,
      'default_words': 300,
      'price_in_eur_per_1k': '0',
      'price_out_eur_per_1k': '0',
      'default': True,
    }
  ]


def test_litellm_backend_lists_the_curated_models_with_prices(
  litellm_client: TestClient,
) -> None:
  models = litellm_client.get('/api/models').json()

  assert [m['id'] for m in models] == [
    'gemini/gemini-flash-lite-latest',
    FLASH,
    'gemini/gemini-pro-latest',
  ]
  assert [m['default'] for m in models] == [False, True, False]
  assert all(m['reasoning'] for m in models)
  flash = models[1]
  assert flash['label'] == 'Gemini Flash (recomendado)'
  # 0.3 USD and 2.5 USD per 1k tokens at the default 0.92 EUR/USD.
  assert flash['price_in_eur_per_1k'] == '0.276'
  assert flash['price_out_eur_per_1k'] == '2.3'
  for model in models:
    assert model['price_in_eur_per_1k'] is None or isinstance(
      model['price_in_eur_per_1k'], str
    )


def test_defaults_use_the_default_profile(litellm_client: TestClient) -> None:
  defaults = litellm_client.get('/api/debates/defaults').json()

  assert defaults['model'] == FLASH
  assert defaults['max_words_per_intervention'] == 200


def test_create_with_a_valid_model_and_words(
  litellm_client: TestClient,
) -> None:
  response = create(
    litellm_client,
    model='gemini/gemini-pro-latest',
    max_words_per_intervention=450,
  )

  assert response.status_code == 201
  config = response.json()['config']
  assert config['model'] == 'gemini/gemini-pro-latest'
  assert config['max_words_per_intervention'] == 450


def test_omitted_words_take_the_model_default(
  litellm_client: TestClient,
) -> None:
  lite = create(litellm_client, model='gemini/gemini-flash-lite-latest')
  default = create(litellm_client)

  assert lite.status_code == 201
  assert lite.json()['config']['max_words_per_intervention'] == 180
  assert default.status_code == 201
  assert default.json()['config']['model'] == FLASH
  assert default.json()['config']['max_words_per_intervention'] == 200


@pytest.mark.parametrize('model', ['fake/debate', 'otro/modelo', ''])
def test_an_unavailable_model_is_rejected(
  litellm_client: TestClient, model: str
) -> None:
  response = create(litellm_client, model=model)

  assert response.status_code == 422
  [error] = response.json()['detail']
  assert error['loc'] == ['body', 'config', 'model']
  assert error['msg'] == 'El modelo seleccionado no está disponible.'


def test_words_outside_the_model_range_are_rejected(
  litellm_client: TestClient,
) -> None:
  response = create(
    litellm_client,
    model='gemini/gemini-flash-lite-latest',
    max_words_per_intervention=1000,
  )

  assert response.status_code == 422
  [error] = response.json()['detail']
  assert error['loc'] == ['body', 'config', 'max_words_per_intervention']
  assert error['msg'] == (
    'Con Gemini Flash-Lite (económico), las palabras por intervención'
    ' deben estar entre 60 y 350.'
  )


def test_default_model_range_applies_when_no_model_is_given(
  litellm_client: TestClient,
) -> None:
  response = create(litellm_client, max_words_per_intervention=30)

  assert response.status_code == 422
  assert 'entre 60 y 400' in response.json()['detail'][0]['msg']


def test_fake_backend_rejects_a_curated_real_model(client: TestClient) -> None:
  assert create(client, model=FLASH).status_code == 422
  assert create(client, model='fake/debate').status_code == 201


def test_a_null_model_is_treated_as_omitted(
  litellm_client: TestClient,
) -> None:
  response = create(litellm_client, model=None)

  assert response.status_code == 201
  config = response.json()['config']
  assert config['model'] == FLASH
  assert config['max_words_per_intervention'] == 200
  bad = create(litellm_client, model=None, max_words_per_intervention=30)
  assert bad.status_code == 422
  assert 'entre 60 y 400' in bad.json()['detail'][0]['msg']


def test_fake_backend_offers_a_curated_default_with_its_own_range(
  settings: Settings,
) -> None:
  # The runtime applies the curated profile of the default model, so the
  # list and the create validation must use that same range.
  curated = settings.model_copy(update={'default_model': FLASH})
  with TestClient(create_app(curated)) as test_client:
    models = test_client.get('/api/models').json()
    accepted = create(test_client, max_words_per_intervention=400)
    rejected = create(test_client, max_words_per_intervention=1000)

  assert [m['id'] for m in models] == [FLASH, 'fake/debate']
  assert (models[0]['min_words'], models[0]['max_words']) == (60, 400)
  assert models[0]['default'] is True
  assert accepted.status_code == 201
  assert rejected.status_code == 422
