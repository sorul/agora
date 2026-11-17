import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from agora.billing.budget import (
  BudgetExceededError,
  BudgetGuard,
  WordTokenCounter,
)
from agora.billing.metered import (
  CostUpdate,
  MeteredLLMClient,
  MissingCostAttributionError,
)
from agora.billing.models import CostRecord, TokenUsage
from agora.billing.pricing import ModelPrice
from agora.llm.fake import FakeLLM
from agora.llm.ports import (
  ChatMessage,
  LLMClient,
  LLMRequest,
  LLMResponse,
  StreamCompleted,
  StreamEvent,
  TextDelta,
)

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
PRICE = ModelPrice(
  input_usd_per_token=Decimal('0.0001'),
  output_usd_per_token=Decimal('0.0002'),
  source='settings',
)
FX = Decimal('0.5')


class MemoryCosts:
  def __init__(self) -> None:
    self.records: list[CostRecord] = []

  async def add(self, record: CostRecord) -> None:
    self.records.append(record)

  async def list_for_debate(self, debate_id: str) -> list[CostRecord]:
    return [r for r in self.records if r.debate_id == debate_id]

  async def total_for_debate(self, debate_id: str) -> Decimal:
    totals = await self.totals_by_agent(debate_id)
    return sum(totals.values(), Decimal('0'))

  async def totals_by_agent(self, debate_id: str) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    for record in await self.list_for_debate(debate_id):
      totals[record.agent_id] = (
        totals.get(record.agent_id, Decimal('0')) + record.cost_eur
      )
    return totals


class StaticPricing:
  def __init__(self, price: ModelPrice | None = PRICE) -> None:
    self.price = price
    self.models: list[str] = []

  def price_for(self, model: str) -> ModelPrice | None:
    self.models.append(model)
    return self.price


class NoUsageLLM:
  """Inner client whose provider reports no usage."""

  async def complete(self, request: LLMRequest) -> LLMResponse:
    return LLMResponse(content='uno dos', model='m', usage=None)

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    yield TextDelta(text='uno ')
    yield StreamCompleted(response=await self.complete(request))


class HangingStreamLLM:
  """Streams one delta, then blocks until cancelled."""

  def __init__(self) -> None:
    self.closed = False

  async def complete(self, request: LLMRequest) -> LLMResponse:
    raise NotImplementedError

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    try:
      yield TextDelta(text='Hola ')
      await asyncio.Event().wait()
      yield TextDelta(text='nunca')
    finally:
      self.closed = True


def make_request(**metadata: str) -> LLMRequest:
  return LLMRequest(
    messages=(ChatMessage(role='user', content='uno dos tres cuatro'),),
    max_tokens=10,
    metadata={
      'debate_id': 'd-1',
      'agent_id': 'pfn',
      'purpose': 'intervention',
      'round_number': '2',
      'intervention_id': 'i-7',
      **metadata,
    },
  )


def make_client(
  inner: LLMClient,
  *,
  budget: BudgetGuard | None = None,
  pricing: StaticPricing | None = None,
  costs: MemoryCosts | None = None,
  observer: object = None,
) -> MeteredLLMClient:
  return MeteredLLMClient(
    inner,
    pricing=pricing or StaticPricing(),
    costs=costs or MemoryCosts(),
    budget=budget or BudgetGuard(Decimal('1')),
    default_model='fake/debate',
    fx_usd_to_eur=FX,
    token_counter=WordTokenCounter(Decimal('1')),
    clock=lambda: NOW,
    observer=observer,  # type: ignore[arg-type]
  )


def test_satisfies_port() -> None:
  client: LLMClient = make_client(FakeLLM(['x']))

  assert client is not None


async def test_complete_records_cost_from_real_usage() -> None:
  costs = MemoryCosts()
  inner = FakeLLM(['uno dos tres'])
  budget = BudgetGuard(Decimal('1'))
  client = make_client(inner, costs=costs, budget=budget)

  response = await client.complete(make_request())

  # usage: 4 prompt words, 3 completion words
  # (4 * 0.0001 + 3 * 0.0002) USD * 0.5 = 0.0005 EUR
  assert response.content == 'uno dos tres'
  assert costs.records == [
    CostRecord(
      debate_id='d-1',
      agent_id='pfn',
      round_number=2,
      intervention_id='i-7',
      purpose='intervention',
      model='fake/debate',
      usage=TokenUsage(prompt_tokens=4, completion_tokens=3),
      cost_eur=Decimal('0.0005'),
      estimated=False,
      pricing_source='settings',
      created_at=NOW,
    )
  ]
  assert budget.spent == Decimal('0.0005')
  assert budget.remaining == Decimal('0.9995')
  assert inner.requests[0].model == 'fake/debate'


async def test_per_request_model_is_priced_and_forwarded() -> None:
  pricing = StaticPricing()
  inner = FakeLLM(['ok'])
  client = make_client(inner, pricing=pricing)

  await client.complete(
    make_request().model_copy(update={'model': 'openai/other'})
  )

  assert pricing.models == ['openai/other']
  assert inner.requests[0].model == 'openai/other'


async def test_refuses_before_calling_when_estimate_exceeds_budget() -> None:
  inner = FakeLLM(['nunca'])
  costs = MemoryCosts()
  # estimate: (4 * 0.0001 + 10 * 0.0002) * 0.5 = 0.0012 EUR
  client = make_client(
    inner, costs=costs, budget=BudgetGuard(Decimal('0.0011'))
  )

  with pytest.raises(BudgetExceededError) as caught:
    await client.complete(make_request())

  assert caught.value.reason == 'budget_exhausted'
  assert caught.value.estimate_eur == Decimal('0.0012')
  assert caught.value.remaining_eur == Decimal('0.0011')
  assert inner.requests == []
  assert costs.records == []


async def test_refuses_when_pricing_is_unknown() -> None:
  inner = FakeLLM(['nunca'])
  client = make_client(inner, pricing=StaticPricing(None))

  with pytest.raises(BudgetExceededError) as caught:
    await client.complete(make_request())

  assert caught.value.reason == 'pricing_unavailable'
  assert inner.requests == []


async def test_missing_usage_records_flagged_estimate() -> None:
  costs = MemoryCosts()
  client = make_client(NoUsageLLM(), costs=costs)

  await client.complete(make_request())

  [record] = costs.records
  assert record.estimated is True
  assert record.usage == TokenUsage(prompt_tokens=4, completion_tokens=10)
  assert record.cost_eur == Decimal('0.0012')


async def test_requires_attribution_metadata() -> None:
  client = make_client(FakeLLM(['x']))
  request = make_request().model_copy(update={'metadata': {'agent_id': 'a'}})

  with pytest.raises(MissingCostAttributionError, match='debate_id'):
    await client.complete(request)


async def test_defaults_max_tokens_so_estimate_is_bounded() -> None:
  inner = FakeLLM(['x'])
  client = make_client(inner)

  await client.complete(make_request().model_copy(update={'max_tokens': None}))

  assert inner.requests[0].max_tokens == 1024


async def test_accumulates_cost_and_breakdown_by_agent() -> None:
  costs = MemoryCosts()
  updates: list[CostUpdate] = []
  client = make_client(
    FakeLLM(['uno', 'uno dos', 'uno']), costs=costs, observer=updates.append
  )

  await client.complete(make_request())
  await client.complete(make_request(agent_id='ufs'))
  await client.complete(make_request())

  # pfn: 2 * (0.0004 + 0.0002) * 0.5; ufs: (0.0004 + 0.0004) * 0.5
  assert await costs.totals_by_agent('d-1') == {
    'pfn': Decimal('0.0006'),
    'ufs': Decimal('0.0004'),
  }
  assert [u.total_eur for u in updates] == [
    Decimal('0.0003'),
    Decimal('0.0007'),
    Decimal('0.0010'),
  ]
  assert updates[-1].by_agent == {
    'pfn': Decimal('0.0006'),
    'ufs': Decimal('0.0004'),
  }
  assert updates[-1].remaining_eur == Decimal('0.9990')
  assert updates[-1].record.agent_id == 'pfn'


async def test_async_observer_is_awaited() -> None:
  seen: list[Decimal] = []

  async def observe(update: CostUpdate) -> None:
    seen.append(update.total_eur)

  client = make_client(FakeLLM(['uno']), observer=observe)

  await client.complete(make_request())

  assert seen == [Decimal('0.0003')]


async def test_streaming_passes_deltas_and_records_once() -> None:
  costs = MemoryCosts()
  client = make_client(FakeLLM(['uno dos tres']), costs=costs)

  events = [event async for event in client.stream(make_request())]

  deltas = [e.text for e in events if isinstance(e, TextDelta)]
  assert ''.join(deltas) == 'uno dos tres'
  assert isinstance(events[-1], StreamCompleted)
  assert len(costs.records) == 1
  assert costs.records[0].cost_eur == Decimal('0.0005')


async def test_streaming_refuses_before_calling_inner() -> None:
  inner = FakeLLM(['nunca'])
  client = make_client(inner, budget=BudgetGuard(Decimal('0.0001')))

  with pytest.raises(BudgetExceededError):
    async for _ in client.stream(make_request()):
      pass

  assert inner.requests == []


async def test_cancelled_stream_records_nothing_and_releases_budget() -> None:
  costs = MemoryCosts()
  inner = HangingStreamLLM()
  budget = BudgetGuard(Decimal('1'))
  client = make_client(inner, costs=costs, budget=budget)
  first_delta = asyncio.Event()

  async def consume() -> None:
    async for event in client.stream(make_request()):
      if isinstance(event, TextDelta):
        first_delta.set()

  task = asyncio.create_task(consume())
  await first_delta.wait()
  task.cancel()
  with pytest.raises(asyncio.CancelledError):
    await task

  assert costs.records == []
  assert budget.remaining == Decimal('1')
  assert inner.closed is True


async def test_failed_call_releases_reservation() -> None:
  budget = BudgetGuard(Decimal('1'))
  client = make_client(FakeLLM([]), budget=budget)

  with pytest.raises(RuntimeError):
    await client.complete(make_request())

  assert budget.remaining == Decimal('1')
