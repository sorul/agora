"""Billing of Perplexity requests through `ExternalSearchService`:
failed answers cost nothing, a success and an interrupted request cost
the fixed price, and the ledger names the provider. Mocked HTTP only."""

import asyncio
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr

from agora.observability.llm import provider_of
from agora.search.errors import SearchProviderError
from agora.search.perplexity import PerplexitySearchProvider
from tests.search.support import Env

PRICE_EUR = Decimal('0.005') * Decimal('0.9')
FOUND = {
  'id': 'x',
  'results': [{'title': 't', 'url': 'https://www.ine.es/a', 'snippet': 's'}],
}


def provider(
  transport: httpx.AsyncBaseTransport, timeout: float = 5
) -> PerplexitySearchProvider:
  return PerplexitySearchProvider(
    api_key=SecretStr('k'), timeout_seconds=timeout, transport=transport
  )


@pytest.mark.parametrize(
  ('status', 'calls'), [(400, 1), (401, 1), (429, 3), (503, 3)]
)
async def test_failed_answers_are_not_billed(
  env: Env, status: int, calls: int
) -> None:
  sent: list[httpx.Request] = []

  def handler(request: httpx.Request) -> httpx.Response:
    sent.append(request)
    return httpx.Response(status, json={'error': {'message': 'm'}})

  with pytest.raises(SearchProviderError):
    await env.service(provider(httpx.MockTransport(handler))).search(
      'paro juvenil', agent_id='a', scope='s'
    )

  rows = await env.ledger()
  assert len(sent) == len(rows) == calls
  assert all(r.accounting_status == 'incomplete' for r in rows)
  assert all(r.cost_eur == 0 for r in rows)
  assert {provider_of(r.model) for r in rows} == {'perplexity'}


async def test_a_success_is_billed_the_fixed_price(env: Env) -> None:
  def handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=FOUND)

  outcome = await env.service(provider(httpx.MockTransport(handler))).search(
    'paro juvenil', agent_id='a', scope='s'
  )

  rows = await env.ledger()
  assert [s.provider for s in outcome.sources] == ['perplexity']
  assert [(r.accounting_status, r.cost_eur) for r in rows] == [
    ('actual', PRICE_EUR)
  ]


async def test_a_cancelled_request_stays_billed(env: Env) -> None:
  class Slow(httpx.AsyncBaseTransport):
    async def handle_async_request(
      self, request: httpx.Request
    ) -> httpx.Response:
      await asyncio.sleep(10)
      raise AssertionError('never answered')

  task = asyncio.create_task(
    env.service(provider(Slow(), timeout=30)).search(
      'paro juvenil', agent_id='a', scope='s'
    )
  )
  await asyncio.sleep(0.05)
  task.cancel()
  with pytest.raises(asyncio.CancelledError):
    await task

  rows = await env.ledger()
  assert [(r.accounting_status, r.cost_eur) for r in rows] == [
    ('incomplete', PRICE_EUR)
  ]
