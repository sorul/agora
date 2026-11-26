"""Shared helpers of the search service tests (the `env` fixture lives
in `conftest.py`)."""

from dataclasses import dataclass, field
from decimal import Decimal

import aiosqlite

from agora.billing.budget import BudgetGuard
from agora.billing.models import CostRecord
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.external_source_repository import (
  SqliteExternalSourceRepository,
)
from agora.search.fake import FakeSearchProvider
from agora.search.models import RawSearchResult, SearchLimits, SearchOutcome
from agora.search.ports import SearchProvider
from agora.search.service import ExternalSearchService
from tests.api.helpers import PARTY_IDS

FX = Decimal('0.9')
PRICE = Decimal('0.005')
LIMITS = SearchLimits(
  max_per_debate=5,
  max_per_scope=2,
  max_results=5,
  max_excerpt_chars=300,
  max_query_chars=60,
  timeout_seconds=0.2,
  max_retries=2,
  retry_backoff_seconds=0.1,
)
RESULTS = [
  RawSearchResult(
    url='https://www.ine.es/prensa/epa.htm',
    title='Encuesta de Población Activa',
    snippet='La tasa de paro se situó en el 11 %.',
  ),
  RawSearchResult(url='http://169.254.169.254/latest', title='Metadatos'),
]


@dataclass
class Env:
  conn: aiosqlite.Connection
  sleeps: list[float] = field(default_factory=list)

  def service(
    self,
    provider: SearchProvider,
    *,
    enabled: bool = True,
    limits: SearchLimits = LIMITS,
    budget: BudgetGuard | None = None,
  ) -> ExternalSearchService:
    async def sleep(seconds: float) -> None:
      self.sleeps.append(seconds)

    return ExternalSearchService(
      'd1',
      web_search_enabled=enabled,
      provider=provider,
      limits=limits,
      budget=budget or BudgetGuard(Decimal('1')),
      costs=SqliteCostRepository(self.conn),
      sources=SqliteExternalSourceRepository(self.conn),
      fx_usd_to_eur=FX,
      sleep=sleep,
    )

  async def ledger(self) -> list[CostRecord]:
    return await SqliteCostRepository(self.conn).list_for_debate('d1')

  @property
  def repo(self) -> SqliteExternalSourceRepository:
    return SqliteExternalSourceRepository(self.conn)


def fake(
  *,
  delay_seconds: float = 0.0,
  errors: list[BaseException] | None = None,
  bills_failed_requests: bool = False,
  bills_interrupted_requests: bool = True,
) -> FakeSearchProvider:
  return FakeSearchProvider(
    default_results=RESULTS,
    price_usd_per_request=PRICE,
    delay_seconds=delay_seconds,
    errors=errors or [],
    bills_failed_requests=bills_failed_requests,
    bills_interrupted_requests=bills_interrupted_requests,
  )


async def search(
  service: ExternalSearchService, query: str, scope: str = 'i1'
) -> SearchOutcome:
  return await service.search(query, agent_id=PARTY_IDS[0], scope=scope)
