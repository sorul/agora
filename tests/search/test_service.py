"""`ExternalSearchService`: source policy, limits, dedup, retries,
cancellation, budget and persistence of external evidence."""

import asyncio
from decimal import Decimal

import pytest

from agora.billing.budget import BudgetExceededError, BudgetGuard
from agora.config import Settings
from agora.debate.models import DebateStatus
from agora.knowledge.errors import ExternalSourceDisabledError
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.external_source_repository import (
  SqliteExternalSourceRepository,
)
from agora.search.disabled import DisabledSearchProvider
from agora.search.errors import (
  SearchCancelledError,
  SearchLimitError,
  SearchProviderError,
  SearchTimeoutError,
)
from agora.search.fake import FakeSearchProvider
from agora.search.models import (
  ExternalSource,
  SearchLimits,
)
from agora.search.service import (
  PURPOSE_SEARCH,
  build_search_provider,
)
from tests.api.helpers import PARTY_IDS
from tests.search.support import (
  FX,
  LIMITS,
  PRICE,
  RESULTS,
  Env,
  fake,
  search,
)

# Source policy.


async def test_search_is_disabled_by_default() -> None:
  provider = build_search_provider(Settings(_env_file=None))

  assert isinstance(provider, DisabledSearchProvider)
  assert provider.enabled is False
  with pytest.raises(ExternalSourceDisabledError):
    await provider.search('paro', max_results=3, language='es', country='ES')


async def test_fake_provider_is_built_only_when_configured() -> None:
  provider = build_search_provider(
    Settings(_env_file=None, search_provider='fake')
  )

  assert isinstance(provider, FakeSearchProvider)
  results = await provider.search(
    'paro juvenil', max_results=3, language='es', country='ES'
  )
  assert 0 < len(results) <= 3


async def test_debate_flag_off_refuses_even_with_a_provider(env: Env) -> None:
  provider = fake()

  with pytest.raises(ExternalSourceDisabledError):
    await search(env.service(provider, enabled=False), 'paro')

  assert provider.calls == []
  assert await env.ledger() == []
  assert await env.repo.list_searches('d1') == []


async def test_disabled_adapter_refuses_with_the_flag_on(env: Env) -> None:
  with pytest.raises(ExternalSourceDisabledError):
    await search(env.service(DisabledSearchProvider()), 'paro')

  assert await env.ledger() == []


# Results, persistence and cost.


async def test_results_are_normalized_persisted_and_charged(env: Env) -> None:
  provider = fake()
  budget = BudgetGuard(Decimal('1'))
  service = env.service(provider, budget=budget)

  outcome = await search(service, '  Paro\njuvenil  ')

  assert outcome.cached is False
  assert outcome.dropped == 1
  [source] = outcome.sources
  assert source.url == 'https://www.ine.es/prensa/epa.htm'
  assert source.publisher == 'INE'
  assert source.source_kind == 'official_statistics'
  assert source.published_date is None
  assert await env.repo.list_sources('d1') == [source]
  [logged] = await env.repo.list_searches('d1')
  assert logged.status == 'completed'
  assert logged.query == 'Paro juvenil'
  assert logged.result_count == 1
  assert logged.dropped_count == 1
  assert logged.source_ids == (source.source_id,)
  [row] = await env.ledger()
  assert row.purpose == PURPOSE_SEARCH == 'search'
  assert row.model == 'fake/search'
  assert row.agent_id == PARTY_IDS[0]
  assert row.accounting_status == 'actual'
  assert row.usage.total_tokens == 0
  assert row.cost_eur == PRICE * FX
  assert logged.cost_call_id == row.call_id
  assert budget.spent == PRICE * FX
  assert budget.remaining == Decimal('1') - PRICE * FX


async def test_only_the_bounded_query_reaches_the_provider(env: Env) -> None:
  provider = fake()

  await search(env.service(provider), 'vivienda ' * 40)

  [call] = provider.calls
  assert len(call.query) <= LIMITS.max_query_chars
  assert call.max_results == LIMITS.max_results
  assert (call.language, call.country) == ('es', 'ES')


# Limits and dedup.


async def test_searches_per_debate_are_limited(env: Env) -> None:
  limits = SearchLimits(**{**LIMITS.__dict__, 'max_per_debate': 2})
  service = env.service(fake(), limits=limits)
  await search(service, 'uno', scope='a')
  await search(service, 'dos', scope='b')

  with pytest.raises(SearchLimitError) as error:
    await search(service, 'tres', scope='c')

  assert error.value.scope == 'debate'
  assert len(await env.ledger()) == 2
  # A new service of the same debate counts the persisted searches.
  with pytest.raises(SearchLimitError):
    await search(env.service(fake(), limits=limits), 'cuatro', scope='d')


async def test_searches_per_intervention_are_limited(env: Env) -> None:
  service = env.service(fake())
  await search(service, 'uno', scope='i1')
  await search(service, 'dos', scope='i1')

  with pytest.raises(SearchLimitError) as error:
    await search(service, 'tres', scope='i1')

  assert error.value.scope == 'intervention'
  await search(service, 'tres', scope='i2')


async def test_equivalent_queries_are_never_paid_twice(env: Env) -> None:
  provider = fake()
  service = env.service(provider)

  first = await search(service, 'Paro juvenil España', scope='a')
  second = await search(service, 'paro  juvenil espana', scope='b')
  third = await search(env.service(provider), 'PARO JUVENIL ESPAÑA', 'c')

  assert len(provider.calls) == 1
  assert len(await env.ledger()) == 1
  assert second.cached is True
  assert third.cached is True
  assert second.sources == first.sources == third.sources
  assert len(await env.repo.list_searches('d1')) == 1


async def test_concurrent_equivalent_queries_share_one_call(env: Env) -> None:
  provider = fake(delay_seconds=0.05)
  service = env.service(provider)

  outcomes = await asyncio.gather(
    search(service, 'paro', scope='a'), search(service, 'Paro', scope='b')
  )

  assert len(provider.calls) == 1
  assert outcomes[0].sources == outcomes[1].sources


async def test_a_waiter_of_a_cancelled_equivalent_search(env: Env) -> None:
  provider = fake(delay_seconds=5)
  limits = SearchLimits(**{**LIMITS.__dict__, 'timeout_seconds': 30})
  service = env.service(provider, limits=limits)
  owner = asyncio.create_task(search(service, 'paro', scope='a'))
  while not provider.calls:
    await asyncio.sleep(0)
  waiter = asyncio.create_task(search(service, 'Paro', scope='b'))
  await asyncio.sleep(0.01)

  owner.cancel()

  with pytest.raises(asyncio.CancelledError):
    await owner
  with pytest.raises(SearchCancelledError):
    await waiter
  assert len(provider.calls) == 1


# Failures.


async def test_timeouts_retry_with_backoff_then_fail_typed(env: Env) -> None:
  provider = fake(delay_seconds=5)

  with pytest.raises(SearchTimeoutError):
    await search(env.service(provider), 'paro')

  assert len(provider.calls) == LIMITS.max_retries + 1
  assert env.sleeps == [0.1, 0.2]
  assert await env.repo.list_sources('d1') == []
  [logged] = await env.repo.list_searches('d1')
  assert logged.status == 'failed'
  assert logged.error == 'timeout'
  rows = await env.ledger()
  # A timed-out request may still be billed: its price stays accounted.
  assert [r.accounting_status for r in rows] == ['incomplete'] * 3
  assert all(r.cost_eur == PRICE * FX for r in rows)


async def test_retryable_provider_errors_are_retried(env: Env) -> None:
  provider = fake(errors=[SearchProviderError('503', retryable=True)])

  outcome = await search(env.service(provider), 'paro')

  assert len(provider.calls) == 2
  assert len(outcome.sources) == 1
  failed, ok = await env.ledger()
  # The fake provider does not bill failed requests by default.
  assert failed.cost_eur == 0
  assert ok.cost_eur == PRICE * FX


async def test_definitive_provider_errors_are_not_retried(env: Env) -> None:
  provider = fake(
    errors=[SearchProviderError('400', retryable=False)],
    bills_failed_requests=True,
  )

  with pytest.raises(SearchProviderError):
    await search(env.service(provider), 'paro')

  assert len(provider.calls) == 1
  [row] = await env.ledger()
  assert row.cost_eur == PRICE * FX
  assert await env.repo.list_sources('d1') == []


async def test_cancellation_propagates_and_keeps_the_launched_cost(
  env: Env,
) -> None:
  provider = fake(delay_seconds=5)
  limits = SearchLimits(**{**LIMITS.__dict__, 'timeout_seconds': 30})
  budget = BudgetGuard(Decimal('1'))
  task = asyncio.create_task(
    search(env.service(provider, limits=limits, budget=budget), 'paro')
  )
  while not provider.calls:
    await asyncio.sleep(0)

  task.cancel()
  with pytest.raises(asyncio.CancelledError):
    await task

  [row] = await env.ledger()
  assert row.accounting_status == 'incomplete'
  assert row.cost_eur == PRICE * FX
  assert budget.spent == PRICE * FX
  [logged] = await env.repo.list_searches('d1')
  assert logged.status == 'cancelled'


async def test_cancellation_of_a_free_interrupted_request(env: Env) -> None:
  provider = fake(delay_seconds=5, bills_interrupted_requests=False)
  limits = SearchLimits(**{**LIMITS.__dict__, 'timeout_seconds': 30})
  task = asyncio.create_task(search(env.service(provider, limits=limits), 'q'))
  while not provider.calls:
    await asyncio.sleep(0)

  task.cancel()
  with pytest.raises(asyncio.CancelledError):
    await task

  [row] = await env.ledger()
  assert row.cost_eur == 0


# Budget.


async def test_unknown_price_refuses_the_search(env: Env) -> None:
  provider = FakeSearchProvider(
    default_results=RESULTS, price_usd_per_request=None
  )

  with pytest.raises(BudgetExceededError) as error:
    await search(env.service(provider), 'paro')

  assert error.value.reason == 'pricing_unavailable'
  assert provider.calls == []
  assert await env.ledger() == []


async def test_exhausted_budget_refuses_the_search(env: Env) -> None:
  provider = fake()
  budget = BudgetGuard(Decimal('0.001'))

  with pytest.raises(BudgetExceededError) as error:
    await search(env.service(provider, budget=budget), 'paro')

  assert error.value.reason == 'budget_exhausted'
  assert provider.calls == []
  assert await env.ledger() == []
  assert budget.committed == 0


# Persistence.


async def test_external_evidence_cascades_on_debate_delete(env: Env) -> None:
  await search(env.service(fake()), 'paro')
  await env.conn.execute(
    "UPDATE debates SET status = 'stopped' WHERE id = 'd1'"
  )
  await env.conn.commit()

  deleted = await SqliteDebateRepository(env.conn).delete(
    'd1', statuses=[DebateStatus.STOPPED]
  )

  assert deleted
  assert await env.repo.list_sources('d1') == []
  assert await env.repo.list_searches('d1') == []


class _FailingSaves(SqliteExternalSourceRepository):
  async def save_sources(
    self, sources: list[ExternalSource], *, debate_id: str
  ) -> list[ExternalSource]:
    raise RuntimeError('disk full')


async def test_a_billed_request_is_logged_when_persistence_fails(
  env: Env,
) -> None:
  service = env.service(fake())
  service._sources = _FailingSaves(env.conn)

  with pytest.raises(RuntimeError):
    await search(service, 'paro')

  [row] = await env.ledger()
  assert row.accounting_status == 'actual'
  [logged] = await env.repo.list_searches('d1')
  assert logged.status == 'failed'
  assert logged.error == 'persistence_failed'
  assert logged.cost_call_id == row.call_id
