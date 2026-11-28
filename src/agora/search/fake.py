"""Deterministic fake search provider for tests and local demos.

No network: results are canned (`results` by exact query, else
`default_results`, else a deterministic demo set derived from the query
hash). `errors` are raised by the next requests, in order; `delay_seconds`
simulates a slow provider. Every request is recorded in `calls`.
"""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from agora.search.models import RawSearchResult, SearchBilling
from agora.search.sanitize import query_hash

DEFAULT_FAKE_PRICE_USD = Decimal('0.005')


@dataclass(frozen=True)
class FakeSearchCall:
  query: str
  max_results: int
  language: str | None
  country: str | None


class FakeSearchProvider:
  name = 'fake'
  ledger_model = 'fake/search'
  enabled = True

  def __init__(
    self,
    *,
    results: Mapping[str, Sequence[RawSearchResult]] | None = None,
    default_results: Sequence[RawSearchResult] | None = None,
    price_usd_per_request: Decimal | None = DEFAULT_FAKE_PRICE_USD,
    bills_failed_requests: bool = False,
    bills_interrupted_requests: bool = True,
    errors: Sequence[BaseException] = (),
    delay_seconds: float = 0.0,
  ) -> None:
    self._results = dict(results or {})
    self._default = None if default_results is None else list(default_results)
    self._errors = list(errors)
    self._delay = delay_seconds
    self.billing = SearchBilling(
      price_usd_per_request=price_usd_per_request,
      bills_failed_requests=bills_failed_requests,
      bills_interrupted_requests=bills_interrupted_requests,
    )
    self.calls: list[FakeSearchCall] = []

  async def search(
    self,
    query: str,
    *,
    max_results: int,
    language: str | None,
    country: str | None,
  ) -> list[RawSearchResult]:
    self.calls.append(FakeSearchCall(query, max_results, language, country))
    if self._delay:
      await asyncio.sleep(self._delay)
    if self._errors:
      raise self._errors.pop(0)
    if query in self._results:
      found = list(self._results[query])
    elif self._default is not None:
      found = list(self._default)
    else:
      found = demo_results(query)
    return found[:max_results]


def demo_results(query: str) -> list[RawSearchResult]:
  """Deterministic demo results, clearly labelled as simulated."""
  key = query_hash(query)[:12]
  return [
    RawSearchResult(
      url=f'https://www.ine.es/buscar/resultado-simulado-{key}',
      title='Resultado simulado: estadística oficial',
      snippet=f'Resultado de búsqueda simulado para «{query}». No es un'
      ' dato real.',
    ),
    RawSearchResult(
      url=f'https://www.boe.es/buscar/resultado-simulado-{key}',
      title='Resultado simulado: legislación',
      snippet='Extracto legislativo simulado. No es un dato real.',
    ),
    RawSearchResult(
      url=f'https://example.com/noticia-simulada-{key}',
      title='Resultado simulado: noticia',
      snippet='Noticia simulada sin valor probatorio.',
    ),
  ]
