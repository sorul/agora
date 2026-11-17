"""`LLMClient` decorator that enforces the budget and records every cost.

It is the only client orchestration receives. Each request must carry
attribution metadata: `debate_id`, `agent_id` and `purpose` (required),
plus optional `round_number` (integer, default 0) and `intervention_id`.

Flow per call:

1. Resolve the model (`request.model` or the default) and its price. An
   unknown price refuses the call (`pricing_unavailable`).
2. Estimate the worst case: counted prompt tokens plus `max_tokens` output
   (defaulted when absent, and forwarded so the bound really holds), and
   reserve it on the `BudgetGuard` or refuse (`budget_exhausted`). The
   inner client is never called when refused.
3. After completion, record a `CostRecord` from the reported usage, or the
   estimate flagged `estimated=True` when usage is missing, then notify
   the optional observer.

Streaming records exactly once, when `StreamCompleted` arrives and before
it is yielded. A stream that fails or is cancelled mid-way records
nothing: the port only reports usage on completion, so any cost would be a
guess. The reservation is released instead. Providers may still bill a
cancelled request; Phase 1 accepts that under-count.
"""

import inspect
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from agora.billing.budget import BudgetGuard, TokenCounter, cost_eur
from agora.billing.models import CostRecord, TokenUsage
from agora.billing.ports import CostRepository
from agora.billing.pricing import ModelPrice, PricingProvider
from agora.llm.ports import (
  LLMClient,
  LLMRequest,
  LLMResponse,
  StreamCompleted,
  StreamEvent,
)
from agora.shared.types import utc_now

DEFAULT_MAX_TOKENS = 1024
_REQUIRED_METADATA = ('debate_id', 'agent_id', 'purpose')


@dataclass(frozen=True)
class CostUpdate:
  """Snapshot sent to the observer after each recorded cost."""

  record: CostRecord
  total_eur: Decimal
  by_agent: dict[str, Decimal]
  remaining_eur: Decimal


CostObserver = Callable[[CostUpdate], Awaitable[None] | None]


class MissingCostAttributionError(ValueError):
  """The request lacks the metadata needed to attribute its cost."""


@dataclass(frozen=True)
class _Prepared:
  request: LLMRequest
  model: str
  price: ModelPrice
  prompt_tokens: int
  max_tokens: int
  estimate_eur: Decimal


class MeteredLLMClient:
  """Budget-guarded, cost-recording wrapper around an inner `LLMClient`."""

  def __init__(
    self,
    inner: LLMClient,
    *,
    pricing: PricingProvider,
    costs: CostRepository,
    budget: BudgetGuard,
    default_model: str,
    fx_usd_to_eur: Decimal,
    token_counter: TokenCounter,
    clock: Callable[[], datetime] = utc_now,
    observer: CostObserver | None = None,
    default_max_tokens: int = DEFAULT_MAX_TOKENS,
  ) -> None:
    self._inner = inner
    self._pricing = pricing
    self._costs = costs
    self._budget = budget
    self._default_model = default_model
    self._fx = fx_usd_to_eur
    self._count_tokens = token_counter
    self._clock = clock
    self._observer = observer
    self._default_max_tokens = default_max_tokens

  @property
  def budget(self) -> BudgetGuard:
    return self._budget

  async def complete(self, request: LLMRequest) -> LLMResponse:
    prepared = self._prepare(request)
    try:
      response = await self._inner.complete(prepared.request)
    except BaseException:
      self._budget.release(prepared.estimate_eur)
      raise
    await self._record(prepared, response)
    return response

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    prepared = self._prepare(request)
    settled = False
    events = self._inner.stream(prepared.request)
    try:
      async for event in events:
        if isinstance(event, StreamCompleted) and not settled:
          settled = True
          await self._record(prepared, event.response)
        yield event
    finally:
      if not settled:
        self._budget.release(prepared.estimate_eur)
      aclose = getattr(events, 'aclose', None)
      if aclose is not None:
        await aclose()

  def _prepare(self, request: LLMRequest) -> _Prepared:
    missing = [k for k in _REQUIRED_METADATA if not request.metadata.get(k)]
    if missing:
      raise MissingCostAttributionError(
        f'missing request metadata: {", ".join(missing)}'
      )
    model = request.model or self._default_model
    price = self._pricing.price_for(model)
    if price is None:
      raise self._budget.pricing_unavailable(model)
    max_tokens = request.max_tokens or self._default_max_tokens
    forwarded = request.model_copy(
      update={'model': model, 'max_tokens': max_tokens}
    )
    prompt_tokens = self._count_tokens(model, forwarded.messages)
    estimate = cost_eur(
      price,
      TokenUsage(prompt_tokens=prompt_tokens, completion_tokens=max_tokens),
      fx_usd_to_eur=self._fx,
    )
    self._budget.reserve(estimate)
    return _Prepared(
      forwarded, model, price, prompt_tokens, max_tokens, estimate
    )

  async def _record(self, prepared: _Prepared, response: LLMResponse) -> None:
    metadata = prepared.request.metadata
    usage = response.usage
    estimated = usage is None
    if usage is None:
      usage = TokenUsage(
        prompt_tokens=prepared.prompt_tokens,
        completion_tokens=prepared.max_tokens,
      )
      cost = prepared.estimate_eur
    else:
      cost = cost_eur(prepared.price, usage, fx_usd_to_eur=self._fx)
    self._budget.settle(prepared.estimate_eur, actual=cost)
    record = CostRecord(
      debate_id=metadata['debate_id'],
      agent_id=metadata['agent_id'],
      round_number=int(metadata.get('round_number', '0')),
      intervention_id=metadata.get('intervention_id'),
      purpose=metadata['purpose'],
      model=prepared.model,
      usage=usage,
      cost_eur=cost,
      estimated=estimated,
      pricing_source=prepared.price.source,
      created_at=self._clock(),
    )
    await self._costs.add(record)
    if self._observer is not None:
      by_agent = await self._costs.totals_by_agent(record.debate_id)
      update = CostUpdate(
        record=record,
        total_eur=sum(by_agent.values(), Decimal('0')),
        by_agent=by_agent,
        remaining_eur=self._budget.remaining,
      )
      result = self._observer(update)
      if inspect.isawaitable(result):
        await result
