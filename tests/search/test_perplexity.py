"""Perplexity Search API adapter (`search_provider=perplexity`).

Every request goes through an `httpx.MockTransport`: no test reaches the
network or spends money.
"""

import datetime as dt
import json
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from agora.config import Settings
from agora.search.errors import SearchProviderError, SearchTimeoutError
from agora.search.models import RawSearchResult
from agora.search.perplexity import (
  PERPLEXITY_PRICE_USD_PER_REQUEST,
  PERPLEXITY_SEARCH_URL,
  PerplexitySearchProvider,
)
from agora.search.service import build_search_provider

KEY = 'pplx-test-secret-key'


def provider(handler: httpx.MockTransport) -> PerplexitySearchProvider:
  return PerplexitySearchProvider(
    api_key=SecretStr(KEY), timeout_seconds=5, transport=handler
  )


def answer(status: int, body: object) -> httpx.MockTransport:
  return httpx.MockTransport(lambda request: httpx.Response(status, json=body))


async def test_the_request_follows_the_search_api_contract() -> None:
  seen: list[httpx.Request] = []

  def handler(request: httpx.Request) -> httpx.Response:
    seen.append(request)
    return httpx.Response(200, json={'results': [], 'id': 'r-1'})

  await provider(httpx.MockTransport(handler)).search(
    'paro juvenil España 2025', max_results=5, language='es', country='ES'
  )

  [request] = seen
  assert request.method == 'POST'
  assert str(request.url) == PERPLEXITY_SEARCH_URL
  assert request.headers['authorization'] == f'Bearer {KEY}'
  assert json.loads(request.content) == {
    'query': 'paro juvenil España 2025',
    'max_results': 5,
    'country': 'ES',
    'search_language_filter': ['es'],
  }


async def test_results_keep_only_what_the_provider_returned() -> None:
  body = {
    'id': 'r-1',
    'results': [
      {
        'title': 'Encuesta de Población Activa',
        'url': 'https://www.ine.es/epa',
        'snippet': 'La tasa de paro se situó en el 11,2 %.',
        'date': '2025-10-24',
        'last_updated': '2025-11-02',
      },
      # Publication date omitted: it stays unknown, never invented.
      {'title': 'BOE', 'url': 'https://www.boe.es/x', 'snippet': 'Ley.'},
      # An unreadable date is dropped, the result kept.
      {'title': 'T', 'url': 'https://e.es/', 'snippet': 'S', 'date': 'ayer'},
    ],
  }

  found = await provider(answer(200, body)).search(
    'paro', max_results=5, language='es', country='ES'
  )

  assert found == [
    RawSearchResult(
      url='https://www.ine.es/epa',
      title='Encuesta de Población Activa',
      snippet='La tasa de paro se situó en el 11,2 %.',
      date=dt.date(2025, 10, 24),
      last_updated=dt.date(2025, 11, 2),
    ),
    RawSearchResult(url='https://www.boe.es/x', title='BOE', snippet='Ley.'),
    RawSearchResult(url='https://e.es/', title='T', snippet='S'),
  ]
  assert all(result.publisher is None for result in found)


async def test_results_without_a_url_are_skipped() -> None:
  body = {'id': 'r', 'results': [{'title': 'x', 'snippet': 'y'}]}

  found = await provider(answer(200, body)).search(
    'q', max_results=3, language=None, country=None
  )

  assert found == []


async def test_language_and_country_are_optional() -> None:
  seen: list[dict[str, object]] = []

  def handler(request: httpx.Request) -> httpx.Response:
    seen.append(json.loads(request.content))
    return httpx.Response(200, json={'results': [], 'id': 'r'})

  await provider(httpx.MockTransport(handler)).search(
    'q', max_results=3, language=None, country=None
  )

  assert seen == [{'query': 'q', 'max_results': 3}]


@pytest.mark.parametrize(
  ('status', 'retryable'),
  [
    (400, False),
    (401, False),
    (403, False),
    (429, True),
    (500, True),
    (503, True),
  ],
)
async def test_error_answers_are_typed_and_never_echo_the_provider(
  status: int, retryable: bool
) -> None:
  body = {'error': {'message': f'bad key {KEY}', 'type': 'x', 'code': status}}

  with pytest.raises(SearchProviderError) as caught:
    await provider(answer(status, body)).search(
      'q', max_results=3, language='es', country='ES'
    )

  assert caught.value.retryable is retryable
  assert caught.value.status_code == status
  assert KEY not in str(caught.value)


async def test_a_malformed_answer_is_a_provider_error() -> None:
  transport = httpx.MockTransport(
    lambda request: httpx.Response(200, content=b'<html>no json</html>')
  )

  with pytest.raises(SearchProviderError) as caught:
    await provider(transport).search(
      'q', max_results=3, language='es', country='ES'
    )

  assert caught.value.retryable is False


async def test_a_network_timeout_is_a_search_timeout() -> None:
  def handler(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout('slow', request=request)

  with pytest.raises(SearchTimeoutError):
    await provider(httpx.MockTransport(handler)).search(
      'q', max_results=3, language='es', country='ES'
    )


async def test_a_connection_failure_is_retryable() -> None:
  def handler(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError('down', request=request)

  with pytest.raises(SearchProviderError) as caught:
    await provider(httpx.MockTransport(handler)).search(
      'q', max_results=3, language='es', country='ES'
    )

  assert caught.value.retryable is True
  assert KEY not in str(caught.value)


def test_pricing_is_the_documented_fixed_price() -> None:
  billing = provider(answer(200, {})).billing

  assert billing.price_usd_per_request == PERPLEXITY_PRICE_USD_PER_REQUEST
  assert billing.price_usd_per_request == Decimal('0.005')
  # 400, 429 and upstream failures are not billed; a request interrupted
  # on our side may still have been served, so it is reserved as billed.
  assert billing.bills_failed_requests is False
  assert billing.bills_interrupted_requests is True


def test_the_ledger_shows_the_provider() -> None:
  adapter = provider(answer(200, {}))

  assert adapter.name == 'perplexity'
  assert adapter.ledger_model == 'perplexity/search'
  assert adapter.enabled is True
  assert KEY not in repr(adapter)


def test_settings_build_the_perplexity_adapter() -> None:
  settings = Settings(
    _env_file=None,
    search_provider='perplexity',
    search_api_key=SecretStr(KEY),
    search_timeout_seconds=7,
  )

  adapter = build_search_provider(settings)

  assert isinstance(adapter, PerplexitySearchProvider)


def test_perplexity_requires_an_api_key() -> None:
  with pytest.raises(ValidationError, match='AGORA_SEARCH_API_KEY'):
    Settings(_env_file=None, search_provider='perplexity')


def test_the_key_never_appears_in_settings_output() -> None:
  settings = Settings(
    _env_file=None,
    search_provider='perplexity',
    search_api_key=SecretStr(KEY),
  )

  assert KEY not in repr(settings)
  assert KEY not in settings.model_dump_json()
