import asyncio
from collections.abc import AsyncIterator, Callable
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
from agora.billing.models import AccountingStatus, CostRecord, TokenUsage
from agora.billing.pricing import ModelPrice
from agora.llm.errors import LLMProviderError, LLMTimeoutError
from agora.llm.fake import FakeLLM, FakeReply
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
  """In-memory ledger: one row per `call_id`, updated in place."""

  def __init__(self) -> None:
    self.records: list[CostRecord] = []
    self.saves: list[CostRecord] = []

  async def add(self, record: CostRecord) -> None:
    self.records.append(record)

  async def save(self, record: CostRecord) -> None:
    self.saves.append(record)
    for index, existing in enumerate(self.records):
      if existing.call_id == record.call_id:
        self.records[index] = record
        return
    self.records.append(record)

  async def totals_by_status(
    self, debate_id: str
  ) -> dict[AccountingStatus, Decimal]:
    totals: dict[AccountingStatus, Decimal] = {}
    for record in await self.list_for_debate(debate_id):
      status = record.accounting_status
      totals[status] = totals.get(status, Decimal('0')) + record.cost_eur
    return totals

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
  monotonic: Callable[[], float] = lambda: 0.0,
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
    monotonic=monotonic,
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
      call_id=costs.records[0].call_id,
      accounting_status='actual',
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
      latency_ms=0,
      end_reason='completed',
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


async def test_failed_call_records_the_prompt_as_incomplete() -> None:
  budget = BudgetGuard(Decimal('1'))
  costs = MemoryCosts()
  client = make_client(FakeLLM([]), budget=budget, costs=costs)

  with pytest.raises(RuntimeError):
    await client.complete(make_request())

  [record] = costs.records
  assert record.accounting_status == 'incomplete'
  assert record.usage == TokenUsage(prompt_tokens=4, completion_tokens=0)
  # 4 * 0.0001 * 0.5
  assert record.cost_eur == Decimal('0.0002')
  assert_settled(budget, spent='0.0002')


# Write-ahead ledger: one row per call, written as `pending` before the
# provider is called and updated in place when the call ends.

# Worst case of `make_request()`: (4 * 0.0001 + 10 * 0.0002) * 0.5.
WORST_CASE = Decimal('0.0012')


def assert_settled(budget: BudgetGuard, *, spent: str) -> None:
  """No reservation is left over and the spend matches the ledger."""
  assert budget.spent == Decimal(spent)
  assert budget.remaining == budget.max_cost_eur - Decimal(spent)


class InspectingLLM:
  """Records what the ledger held when the provider was called."""

  def __init__(self, costs: MemoryCosts) -> None:
    self.costs = costs
    self.seen: list[CostRecord] = []

  async def complete(self, request: LLMRequest) -> LLMResponse:
    self.seen = list(self.costs.records)
    return LLMResponse(
      content='uno',
      model='m',
      usage=TokenUsage(prompt_tokens=4, completion_tokens=1),
    )

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    yield StreamCompleted(response=await self.complete(request))


class ScriptedStreamLLM:
  """Streams `deltas`, then blocks, raises `error` or completes."""

  def __init__(
    self,
    deltas: tuple[str, ...] = (),
    *,
    hang: bool = False,
    error: BaseException | None = None,
    usage: TokenUsage | None = None,
  ) -> None:
    self.deltas = deltas
    self.hang = hang
    self.error = error
    self.usage = usage
    self.closed = False

  async def complete(self, request: LLMRequest) -> LLMResponse:
    raise NotImplementedError

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    try:
      for delta in self.deltas:
        yield TextDelta(text=delta)
      if self.hang:
        await asyncio.Event().wait()
      if self.error is not None:
        raise self.error
      response = LLMResponse(
        content=''.join(self.deltas), model='m', usage=self.usage
      )
      yield StreamCompleted(response=response)
    finally:
      self.closed = True


async def run_until_tokens(
  client: MeteredLLMClient, tokens: int
) -> asyncio.Task[None]:
  """Start consuming a stream; return once `tokens` deltas arrived."""
  ready = asyncio.Event()
  seen = 0

  async def consume() -> None:
    nonlocal seen
    if tokens == 0:
      ready.set()
    async for event in client.stream(make_request()):
      if isinstance(event, TextDelta):
        seen += 1
        if seen >= tokens:
          ready.set()

  task = asyncio.create_task(consume())
  await ready.wait()
  # Let the consumer reach the inner client's blocking await.
  for _ in range(5):
    await asyncio.sleep(0)
  return task


async def test_pending_row_is_written_before_the_provider_is_called() -> None:
  costs = MemoryCosts()
  inner = InspectingLLM(costs)
  client = make_client(inner, costs=costs)

  await client.complete(make_request())

  [pending] = inner.seen
  assert pending.accounting_status == 'pending'
  assert pending.estimated is True
  assert pending.cost_eur == WORST_CASE
  assert pending.usage == TokenUsage(prompt_tokens=4, completion_tokens=10)
  [final] = costs.records
  assert final.call_id == pending.call_id
  assert final.accounting_status == 'actual'
  assert final.estimated is False


async def test_each_call_gets_its_own_call_id() -> None:
  costs = MemoryCosts()
  client = make_client(FakeLLM(['uno', 'dos']), costs=costs)

  await client.complete(make_request())
  await client.complete(make_request())

  assert len({r.call_id for r in costs.records}) == 2
  assert [s.accounting_status for s in costs.saves] == [
    'pending',
    'actual',
    'pending',
    'actual',
  ]


async def test_cancel_before_generation_records_prompt_only() -> None:
  costs = MemoryCosts()
  budget = BudgetGuard(Decimal('1'))
  inner = ScriptedStreamLLM(hang=True)
  client = make_client(inner, costs=costs, budget=budget)

  task = await run_until_tokens(client, 0)
  task.cancel()
  with pytest.raises(asyncio.CancelledError):
    await task

  [record] = costs.records
  assert record.accounting_status == 'incomplete'
  assert record.estimated is True
  assert record.usage == TokenUsage(prompt_tokens=4, completion_tokens=0)
  assert record.cost_eur == Decimal('0.0002')
  assert_settled(budget, spent='0.0002')
  assert inner.closed is True


async def test_cancel_during_streaming_counts_partial_output() -> None:
  costs = MemoryCosts()
  budget = BudgetGuard(Decimal('1'))
  inner = ScriptedStreamLLM(('Hola ', 'a todos '), hang=True)
  client = make_client(inner, costs=costs, budget=budget)

  task = await run_until_tokens(client, 2)
  task.cancel()
  with pytest.raises(asyncio.CancelledError):
    await task

  [record] = costs.records
  assert record.accounting_status == 'incomplete'
  # 3 words received, counted with the injected counter (1 token/word).
  assert record.usage == TokenUsage(prompt_tokens=4, completion_tokens=3)
  # (4 * 0.0001 + 3 * 0.0002) * 0.5
  assert record.cost_eur == Decimal('0.0005')
  assert_settled(budget, spent='0.0005')


async def test_consumer_closing_early_records_partial_output() -> None:
  costs = MemoryCosts()
  budget = BudgetGuard(Decimal('1'))
  inner = ScriptedStreamLLM(('uno ', 'dos ', 'tres'))
  client = make_client(inner, costs=costs, budget=budget)

  stream = client.stream(make_request())
  first = await anext(stream)
  await stream.aclose()  # type: ignore[attr-defined]

  assert first == TextDelta(text='uno ')
  [record] = costs.records
  assert record.accounting_status == 'incomplete'
  assert record.usage.completion_tokens == 1
  # (4 * 0.0001 + 1 * 0.0002) * 0.5
  assert_settled(budget, spent='0.0003')
  assert inner.closed is True


async def test_stream_error_after_partial_output_is_incomplete() -> None:
  costs = MemoryCosts()
  budget = BudgetGuard(Decimal('1'))
  error = LLMProviderError('fallo', model='m')
  inner = ScriptedStreamLLM(('uno dos ',), error=error)
  client = make_client(inner, costs=costs, budget=budget)

  with pytest.raises(LLMProviderError):
    async for _ in client.stream(make_request()):
      pass

  [record] = costs.records
  assert record.accounting_status == 'incomplete'
  assert record.usage.completion_tokens == 2
  assert_settled(budget, spent='0.0004')


async def test_timeout_is_recorded_as_incomplete() -> None:
  class TimeoutLLM:
    async def complete(self, request: LLMRequest) -> LLMResponse:
      raise LLMTimeoutError('timeout', model='m')

    async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
      raise LLMTimeoutError('timeout', model='m')
      yield  # pragma: no cover

  costs = MemoryCosts()
  budget = BudgetGuard(Decimal('1'))
  client = make_client(TimeoutLLM(), costs=costs, budget=budget)

  with pytest.raises(LLMTimeoutError):
    await client.complete(make_request())
  with pytest.raises(LLMTimeoutError):
    async for _ in client.stream(make_request()):
      pass

  assert [r.accounting_status for r in costs.records] == [
    'incomplete',
    'incomplete',
  ]
  assert_settled(budget, spent='0.0004')


async def test_stream_without_usage_is_estimated() -> None:
  costs = MemoryCosts()
  budget = BudgetGuard(Decimal('1'))
  client = make_client(ScriptedStreamLLM(('uno ',)), costs=costs, budget=budget)

  async for _ in client.stream(make_request()):
    pass

  [record] = costs.records
  assert record.accounting_status == 'estimated'
  assert record.estimated is True
  assert record.cost_eur == WORST_CASE
  assert_settled(budget, spent=str(WORST_CASE))


async def test_completed_stream_records_actual_once() -> None:
  costs = MemoryCosts()
  updates: list[CostUpdate] = []
  usage = TokenUsage(prompt_tokens=4, completion_tokens=2)
  client = make_client(
    ScriptedStreamLLM(('uno ', 'dos'), usage=usage),
    costs=costs,
    observer=updates.append,
  )

  async for _ in client.stream(make_request()):
    pass

  [record] = costs.records
  assert record.accounting_status == 'actual'
  assert [s.accounting_status for s in costs.saves] == ['pending', 'actual']
  assert [u.by_status for u in updates] == [{'actual': Decimal('0.0004')}]


async def test_cancellation_cannot_skip_the_ledger_update() -> None:
  class SlowCosts(MemoryCosts):
    def __init__(self) -> None:
      super().__init__()
      self.writing = asyncio.Event()

    async def save(self, record: CostRecord) -> None:
      if record.accounting_status != 'pending':
        self.writing.set()
        await asyncio.sleep(0.05)
      await super().save(record)

  costs = SlowCosts()
  budget = BudgetGuard(Decimal('1'))
  client = make_client(
    ScriptedStreamLLM(('uno ',), hang=True), costs=costs, budget=budget
  )

  task = await run_until_tokens(client, 1)
  task.cancel()
  await costs.writing.wait()
  task.cancel()  # a second cancellation while the update is being written
  with pytest.raises(asyncio.CancelledError):
    await task

  [record] = costs.records
  assert record.accounting_status == 'incomplete'
  assert_settled(budget, spent='0.0003')


async def test_complete_preserves_the_finish_reason() -> None:
  client = make_client(FakeLLM([FakeReply('uno dos', finish_reason='length')]))

  response = await client.complete(make_request())

  assert response.finish_reason == 'length'


async def test_stream_preserves_the_finish_reason() -> None:
  client = make_client(FakeLLM([FakeReply('uno dos', finish_reason='length')]))

  events = [e async for e in client.stream(make_request())]

  final = events[-1]
  assert isinstance(final, StreamCompleted)
  assert final.response.finish_reason == 'length'
