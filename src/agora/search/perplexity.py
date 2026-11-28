"""Perplexity Search API adapter (`search_provider=perplexity`).

`POST https://api.perplexity.ai/search` with a Bearer key returns ranked
results (`title`, `url`, `snippet`, and `date` / `last_updated` only when
known); it never generates an answer. Only the bounded query, the result
count and the language/country filters are sent: no conversation
history, no local document text. Agora never fetches the result pages:
the provider's extracted snippet is the excerpt.

Pricing (https://docs.perplexity.ai/getting-started/pricing): a fixed
USD 0.005 per successful request, no token charges; 400, 429 and
upstream failures are not billed. A request interrupted on Agora's side
(timeout, cancellation) may still have been served, so it stays billed.

Errors never carry the provider's message (it may echo request details)
nor the key: 429 and 5xx answers and connection failures are retryable,
other error answers (bad request, authentication) are not.
"""

import datetime as dt
from decimal import Decimal
from typing import Any

import httpx
from pydantic import SecretStr

from agora.search.errors import SearchProviderError, SearchTimeoutError
from agora.search.models import RawSearchResult, SearchBilling

__all__ = [
  'PERPLEXITY_PRICE_USD_PER_REQUEST',
  'PERPLEXITY_SEARCH_URL',
  'PerplexitySearchProvider',
]

PERPLEXITY_SEARCH_URL = 'https://api.perplexity.ai/search'
PERPLEXITY_PRICE_USD_PER_REQUEST = Decimal('0.005')
# The API accepts 1-20 results for web searches.
MAX_RESULTS = 20


class PerplexitySearchProvider:
  name = 'perplexity'
  ledger_model = 'perplexity/search'
  enabled = True
  billing = SearchBilling(
    price_usd_per_request=PERPLEXITY_PRICE_USD_PER_REQUEST,
    bills_failed_requests=False,
    bills_interrupted_requests=True,
  )

  def __init__(
    self,
    *,
    api_key: SecretStr,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None = None,
  ) -> None:
    self._api_key = api_key
    self._timeout = timeout_seconds
    self._transport = transport

  def __repr__(self) -> str:
    return 'PerplexitySearchProvider()'

  async def search(
    self,
    query: str,
    *,
    max_results: int,
    language: str | None,
    country: str | None,
  ) -> list[RawSearchResult]:
    body: dict[str, Any] = {
      'query': query,
      'max_results': max(1, min(max_results, MAX_RESULTS)),
    }
    if country:
      body['country'] = country
    if language:
      body['search_language_filter'] = [language]
    headers = {
      'Authorization': f'Bearer {self._api_key.get_secret_value()}',
      'Content-Type': 'application/json',
    }
    try:
      async with httpx.AsyncClient(
        timeout=self._timeout,
        transport=self._transport,
        follow_redirects=False,
      ) as client:
        response = await client.post(
          PERPLEXITY_SEARCH_URL, json=body, headers=headers
        )
    except httpx.TimeoutException:
      raise SearchTimeoutError('perplexity request timed out') from None
    except httpx.TransportError:
      raise SearchProviderError(
        'perplexity connection failed', retryable=True
      ) from None
    status = response.status_code
    if status != 200:
      raise SearchProviderError(
        f'perplexity answered {status}',
        retryable=status == 429 or status >= 500,
        status_code=status,
      )
    try:
      payload = response.json()
      results = payload['results']
      if not isinstance(results, list):
        raise TypeError
    except (ValueError, KeyError, TypeError):
      raise SearchProviderError(
        'perplexity answer is malformed', status_code=status
      ) from None
    return [found for item in results if (found := _result(item)) is not None]


def _result(item: object) -> RawSearchResult | None:
  if not isinstance(item, dict):
    return None
  url = item.get('url')
  if not isinstance(url, str) or not url:
    return None
  return RawSearchResult(
    url=url,
    title=_text(item.get('title')),
    snippet=_text(item.get('snippet')),
    date=_date(item.get('date')),
    last_updated=_date(item.get('last_updated')),
  )


def _text(value: object) -> str | None:
  return value if isinstance(value, str) and value else None


def _date(value: object) -> dt.date | None:
  """A `YYYY-MM-DD` date; anything else stays unknown, never guessed."""
  if not isinstance(value, str):
    return None
  try:
    return dt.date.fromisoformat(value)
  except ValueError:
    return None
