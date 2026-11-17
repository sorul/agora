"""`LLMClient` decorator that enforces the budget and records every cost.

It is the only client orchestration receives. Each request must carry
attribution metadata: `debate_id`, `agent_id` and `purpose` (required),
plus optional `round_number` (integer, default 0) and `intervention_id`.

Flow per call (a write-ahead ledger, one row per call):

1. Resolve the model (`request.model` or the default) and its price. An
   unknown price refuses the call (`pricing_unavailable`).
2. Estimate the worst case: counted prompt tokens plus `max_tokens` output
   (defaulted when absent, and forwarded so the bound really holds), and
   reserve it on the `BudgetGuard` or refuse (`budget_exhausted`). The
   inner client is never called when refused.
3. Write the call's row as `pending` with the worst case, *before* the
   provider is called, so a crash still leaves a trace of the call.
4. When the call ends, update that same row (no double counting):
   `actual` from the reported usage, `estimated` (the worst case) when the
   call finished without usage, or `incomplete` when it was cancelled,
   failed, timed out or the consumer closed the stream early. Incomplete
   rows hold a conservative estimate: the prompt tokens plus the tokens of
   the output received so far (counted with the token counter). The
   reservation is settled with the recorded cost, so the guard's spend
   always matches the ledger, then the optional observer is notified.

The final update runs to completion even if the calling task is cancelled
(again) meanwhile; the cancellation is re-raised afterwards. Providers
may bill slightly more than an incomplete estimate (for example tokens
generated but never delivered); that residual uncertainty is why such rows
are flagged as estimates.
"""

import asyncio
import inspect
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from agora.billing.budget import BudgetGuard, TokenCounter, cost_eur
from agora.billing.models import AccountingStatus, CostRecord, TokenUsage
from agora.billing.ports import CostRepository
from agora.billing.pricing import ModelPrice, PricingProvider
from agora.llm.ports import (
  ChatMessage,
  LLMClient,
  LLMRequest,
  LLMResponse,
  StreamCompleted,
  StreamEvent,
  TextDelta,
)
from agora.shared.types import utc_now

logger = logging.getLogger(__name__)

DEFAULT_MAX_TOKENS = 1024
_REQUIRED_METADATA = ('debate_id', 'agent_id', 'purpose')


@dataclass(frozen=True)
class CostUpdate:
  """Snapshot sent to the observer after each recorded cost."""

  record: CostRecord
  total_eur: Decimal
  by_agent: dict[str, Decimal]
  remaining_eur: Decimal
  by_status: dict[AccountingStatus, Decimal] = field(default_factory=dict)


CostObserver = Callable[[CostUpdate], Awaitable[None] | None]


class MissingCostAttributionError(ValueError):
  """The request lacks the metadata needed to attribute its cost."""


@dataclass(frozen=True)
class _Call:
  request: LLMRequest
  price: ModelPrice
  pending: CostRecord

  @property
  def model(self) -> str:
    return self.pending.model

  @property
  def prompt_tokens(self) -> int:
    return self.pending.usage.prompt_tokens

  @property
  def estimate_eur(self) -> Decimal:
    return self.pending.cost_eur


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
    call = await self._open(request)
    try:
      response = await self._inner.complete(call.request)
    except BaseException:
      await self._close_incomplete(call, '')
      raise
    await _run_to_completion(self._finish_response(call, response))
    return response

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    call = await self._open(request)
    received: list[str] = []
    settled = False
    events = self._inner.stream(call.request)
    try:
      async for event in events:
        if isinstance(event, TextDelta):
          received.append(event.text)
        elif isinstance(event, StreamCompleted) and not settled:
          settled = True
          await _run_to_completion(self._finish_response(call, event.response))
        yield event
    finally:
      try:
        aclose = getattr(events, 'aclose', None)
        if aclose is not None:
          await aclose()
      finally:
        if not settled:
          await self._close_incomplete(call, ''.join(received))

  async def _open(self, request: LLMRequest) -> _Call:
    """Reserve the worst case and write the call's `pending` row."""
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
    worst_case = TokenUsage(
      prompt_tokens=prompt_tokens, completion_tokens=max_tokens
    )
    estimate = cost_eur(price, worst_case, fx_usd_to_eur=self._fx)
    self._budget.reserve(estimate)
    metadata = forwarded.metadata
    pending = CostRecord(
      debate_id=metadata['debate_id'],
      agent_id=metadata['agent_id'],
      round_number=int(metadata.get('round_number', '0')),
      intervention_id=metadata.get('intervention_id'),
      purpose=metadata['purpose'],
      model=model,
      usage=worst_case,
      cost_eur=estimate,
      accounting_status='pending',
      pricing_source=price.source,
      created_at=self._clock(),
    )
    try:
      await _run_to_completion(self._costs.save(pending))
    except BaseException:
      self._budget.release(estimate)
      raise
    return _Call(forwarded, price, pending)

  async def _finish_response(self, call: _Call, response: LLMResponse) -> None:
    if response.usage is None:
      await self._finish(call, 'estimated', call.pending.usage)
    else:
      await self._finish(call, 'actual', response.usage)

  async def _close_incomplete(self, call: _Call, received: str) -> None:
    """Record an interrupted call; never masks the original exception."""
    usage = TokenUsage(
      prompt_tokens=call.prompt_tokens,
      completion_tokens=self._count_output(call.model, received),
    )
    try:
      await _run_to_completion(self._finish(call, 'incomplete', usage))
    except Exception as error:
      logger.error(
        'Could not record interrupted LLM call %s: %s',
        call.pending.call_id,
        type(error).__name__,
      )

  def _count_output(self, model: str, text: str) -> int:
    if not text.strip():
      return 0
    return self._count_tokens(
      model, (ChatMessage(role='assistant', content=text),)
    )

  async def _finish(
    self, call: _Call, status: AccountingStatus, usage: TokenUsage
  ) -> None:
    if status == 'estimated':
      cost = call.estimate_eur
    else:
      cost = cost_eur(call.price, usage, fx_usd_to_eur=self._fx)
    self._budget.settle(call.estimate_eur, actual=cost)
    record = CostRecord.model_validate(
      {
        **call.pending.model_dump(),
        'usage': usage,
        'cost_eur': cost,
        'accounting_status': status,
      }
    )
    await self._costs.save(record)
    if self._observer is not None:
      by_agent = await self._costs.totals_by_agent(record.debate_id)
      update = CostUpdate(
        record=record,
        total_eur=sum(by_agent.values(), Decimal('0')),
        by_agent=by_agent,
        remaining_eur=self._budget.remaining,
        by_status=await self._costs.totals_by_status(record.debate_id),
      )
      result = self._observer(update)
      if inspect.isawaitable(result):
        await result


async def _run_to_completion[T](coro: Coroutine[Any, Any, T]) -> T:
  """Await `coro` even if the caller is cancelled meanwhile.

  The work keeps running in its own task; a cancellation of the caller is
  re-raised only once it has finished, so ledger writes cannot be skipped
  or left half-done on a connection that is about to be rolled back.
  """
  task = asyncio.ensure_future(coro)
  cancelled = False
  while not task.done():
    try:
      await asyncio.shield(task)
    except asyncio.CancelledError:
      if task.done():
        break
      cancelled = True
  if cancelled:
    if not task.cancelled() and task.exception() is not None:
      logger.error(
        'Ledger write failed during cancellation: %s',
        type(task.exception()).__name__,
      )
    raise asyncio.CancelledError
  return task.result()
