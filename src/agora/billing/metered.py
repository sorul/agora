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

Why each call ended is stored on its row (`end_reason`, see
`agora.billing.models.CallEndReason`): `completed`, a `cancelled_*`
reason (expected, never an error) or a `failed_*` one. A consumer that
closes a stream on purpose says why with `call_end_reason` around the
close (for example `cancelled_web_search_retry`); a task cancelled by
the moderator gets the reason the runner noted for its debate
(`note_cancellation`). A call refused by the budget writes no row and is
logged as `llm.call.refused`.

Diagnostics: each call's ledger `call_id` is its `llm_call_id`. It is
bound with the request's attribution into the logging context while the
metered client works on the call (the whole call for `complete`; for
`stream`, around the metered steps only, since an async generator cannot
hold a context across its yields), and every outcome is logged as an
`llm.call.*` event (see `agora.observability.llm`). The row also stores
the provider call's latency. The adapters do not retry, so `attempts` is
always 1; a caller that retries makes a new call with its own row. A
caller that must know the id before the call (to trace it even when the
call fails) may set `metadata['llm_call_id']` to a fresh 32-digit hex
id; any other value is ignored and an id generated.

Aggregate reservations: `estimate(request)` returns the worst case
`_open` would reserve for the request, so a caller can hold the sum of
several calls on the guard first (`BudgetGuard.reserve_batch`). A
request whose `metadata['budget_hold']` names such a hold claims it
when it opens (see `BudgetGuard.reserve`); everything after that
(settle, release, the ledger row) is the same as for any call.

The final update runs to completion even if the calling task is cancelled
(again) meanwhile; the cancellation is re-raised afterwards. Providers
may bill slightly more than an incomplete estimate (for example tokens
generated but never delivered); that residual uncertainty is why such rows
are flagged as estimates.
"""

import asyncio
import inspect
import logging
import re
import time
from collections.abc import (
  AsyncIterator,
  Awaitable,
  Callable,
  Coroutine,
  Iterator,
)
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from agora.billing.budget import (
  BudgetExceededError,
  BudgetGuard,
  TokenCounter,
  cost_eur,
)
from agora.billing.models import (
  AccountingStatus,
  CallEndReason,
  CostRecord,
  TokenUsage,
  format_eur,
)
from agora.billing.ports import CostRepository
from agora.billing.pricing import ModelPrice, PricingProvider
from agora.llm.errors import LLMError, LLMTimeoutError
from agora.llm.ports import (
  ChatMessage,
  LLMClient,
  LLMRequest,
  LLMResponse,
  StreamCompleted,
  StreamEvent,
  TextDelta,
)
from agora.observability.context import bind_log_context
from agora.observability.llm import log_llm_event, provider_of
from agora.shared.types import utc_now

logger = logging.getLogger(__name__)

DEFAULT_MAX_TOKENS = 1024
BUDGET_HOLD_METADATA = 'budget_hold'
_REQUIRED_METADATA = ('debate_id', 'agent_id', 'purpose')
_CALL_ID = re.compile(r'[0-9a-f]{32}')

# Why the consumer is closing a stream (see `call_end_reason`).
_CLOSE_REASON: ContextVar[CallEndReason | None] = ContextVar(
  'agora_llm_close_reason', default=None
)
# The runner's cancellation reason per debate (see `note_cancellation`).
_CANCELLATIONS: dict[str, str] = {}
CANCEL_END_REASONS: dict[str, CallEndReason] = {
  'moderator_pause': 'cancelled_moderator_pause',
  'moderator_stop': 'cancelled_moderator_stop',
  'moderator_message': 'cancelled_moderator_message',
  'moderator_ended': 'cancelled_moderator_ended',
  'server_shutdown': 'cancelled_server_shutdown',
}


@contextmanager
def call_end_reason(reason: CallEndReason | None) -> Iterator[None]:
  """Record `reason` as the end reason of the streams the caller closes
  inside the block (`None` keeps the default `cancelled_closed_early`).

  `aclose()` runs the metered stream's cleanup in the caller's context,
  so the reason reaches the call's ledger row."""
  token = _CLOSE_REASON.set(reason)
  try:
    yield
  finally:
    _CLOSE_REASON.reset(token)


def note_cancellation(debate_id: str, reason: str) -> None:
  """Before cancelling a debate's task: the calls it cancels end with
  the matching `cancelled_*` reason (`CANCEL_END_REASONS`; an unknown
  reason is plain `cancelled`) until `forget_cancellation`."""
  _CANCELLATIONS[debate_id] = reason


def forget_cancellation(debate_id: str) -> None:
  _CANCELLATIONS.pop(debate_id, None)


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
  started: float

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
    monotonic: Callable[[], float] = time.monotonic,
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
    self._monotonic = monotonic

  @property
  def budget(self) -> BudgetGuard:
    return self._budget

  async def complete(self, request: LLMRequest) -> LLMResponse:
    call_id = _call_id(request)
    with bind_log_context(**_log_ids(request, call_id)):
      call = await self._open(request, call_id)
      try:
        response = await self._inner.complete(call.request)
      except BaseException as error:
        await self._close_incomplete(call, '', error)
        raise
      await run_to_completion(self._finish_response(call, response))
      return response

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    call_id = _call_id(request)
    ids = _log_ids(request, call_id)
    with bind_log_context(**ids):
      call = await self._open(request, call_id)
    received: list[str] = []
    settled = False
    error: BaseException | None = None
    events = self._inner.stream(call.request)
    try:
      async for event in events:
        if isinstance(event, TextDelta):
          received.append(event.text)
        elif isinstance(event, StreamCompleted) and not settled:
          settled = True
          with bind_log_context(**ids):
            await run_to_completion(self._finish_response(call, event.response))
        yield event
    except BaseException as exc:
      error = exc
      raise
    finally:
      try:
        aclose = getattr(events, 'aclose', None)
        if aclose is not None:
          await aclose()
      finally:
        if not settled:
          with bind_log_context(**ids):
            await self._close_incomplete(call, ''.join(received), error)

  def estimate(self, request: LLMRequest) -> Decimal:
    """The worst case (EUR) `request` would reserve when it opens;
    raises `BudgetExceededError` (`pricing_unavailable`) for a model
    without a known price. Reserves nothing."""
    return self._worst_case(request)[3]

  def _worst_case(
    self, request: LLMRequest
  ) -> tuple[LLMRequest, ModelPrice, TokenUsage, Decimal]:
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
    return forwarded, price, worst_case, estimate

  async def _open(self, request: LLMRequest, call_id: str) -> _Call:
    """Reserve the worst case and write the call's `pending` row."""
    missing = [k for k in _REQUIRED_METADATA if not request.metadata.get(k)]
    if missing:
      raise MissingCostAttributionError(
        f'missing request metadata: {", ".join(missing)}'
      )
    forwarded, price, worst_case, estimate = self._worst_case(request)
    model = forwarded.model or self._default_model
    max_tokens = worst_case.completion_tokens
    try:
      self._budget.reserve(
        estimate, hold=request.metadata.get(BUDGET_HOLD_METADATA) or None
      )
    except BudgetExceededError as refused:
      log_llm_event(
        'llm.call.refused',
        logging.INFO,
        {
          'llm_call_id': call_id,
          'model': model,
          'provider': provider_of(model),
          'purpose': request.metadata['purpose'],
          'agent_id': request.metadata['agent_id'],
          'debate_id': request.metadata['debate_id'],
          'estimated_cost_eur': format_eur(estimate),
          'reason': refused.reason,
          'end_reason': 'budget_refused',
        },
      )
      raise
    metadata = forwarded.metadata
    pending = CostRecord(
      call_id=call_id,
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
      await run_to_completion(self._costs.save(pending))
    except BaseException:
      self._budget.release(estimate)
      raise
    log_llm_event(
      'llm.call.started',
      logging.DEBUG,
      _event_fields(pending, estimate=estimate, max_tokens=max_tokens),
    )
    return _Call(forwarded, price, pending, self._monotonic())

  async def _finish_response(self, call: _Call, response: LLMResponse) -> None:
    outcome = _Outcome(
      'llm.call.completed',
      logging.INFO,
      {'finish_reason': response.finish_reason},
      end_reason='completed',
    )
    if response.usage is None:
      await self._finish(call, 'estimated', call.pending.usage, outcome)
    else:
      await self._finish(call, 'actual', response.usage, outcome)

  async def _close_incomplete(
    self, call: _Call, received: str, error: BaseException | None
  ) -> None:
    """Record an interrupted call; never masks the original exception."""
    usage = TokenUsage(
      prompt_tokens=call.prompt_tokens,
      completion_tokens=self._count_output(call.model, received),
    )
    outcome = _interrupted(error, call.pending.debate_id)
    try:
      await run_to_completion(self._finish(call, 'incomplete', usage, outcome))
    except Exception as write_error:
      logger.error(
        'Could not record interrupted LLM call %s: %s',
        call.pending.call_id,
        type(write_error).__name__,
      )

  def _count_output(self, model: str, text: str) -> int:
    if not text.strip():
      return 0
    return self._count_tokens(
      model, (ChatMessage(role='assistant', content=text),)
    )

  async def _finish(
    self,
    call: _Call,
    status: AccountingStatus,
    usage: TokenUsage,
    outcome: '_Outcome',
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
        'latency_ms': _elapsed_ms(call.started, self._monotonic()),
        'end_reason': outcome.end_reason,
      }
    )
    await self._costs.save(record)
    log_llm_event(
      outcome.event,
      outcome.level,
      {**_event_fields(record, estimate=call.estimate_eur), **outcome.extra},
    )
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


@dataclass(frozen=True)
class _Outcome:
  """The `llm.call.*` event that closes a call."""

  event: str
  level: int
  extra: dict[str, object] = field(default_factory=dict)
  end_reason: CallEndReason | None = None


def _cancelled(reason: str, end_reason: CallEndReason) -> _Outcome:
  return _Outcome(
    'llm.call.cancelled',
    logging.INFO,
    {'reason': reason, 'end_reason': end_reason},
    end_reason=end_reason,
  )


def _interrupted(error: BaseException | None, debate_id: str) -> _Outcome:
  """Classify why a call ended without a completed response.

  Only the error *type* (and an adapter's safe provider diagnostics) is
  logged, never its message, which may echo request details.
  """
  if isinstance(error, asyncio.CancelledError):
    noted = _CANCELLATIONS.get(debate_id)
    if noted is None:
      return _cancelled('cancelled', 'cancelled')
    return _cancelled('cancelled', CANCEL_END_REASONS.get(noted, 'cancelled'))
  if isinstance(error, GeneratorExit):
    return _cancelled(
      'closed_early', _CLOSE_REASON.get() or 'cancelled_closed_early'
    )
  if error is None:
    return _Outcome(
      'llm.call.failed',
      logging.WARNING,
      {
        'error_type': 'stream_ended_without_completion',
        'end_reason': 'failed_invalid_output',
      },
      end_reason='failed_invalid_output',
    )
  extra: dict[str, object] = {'error_type': type(error).__name__}
  if isinstance(error, LLMError):
    extra['provider_error'] = error.provider_error
    extra['status_code'] = error.status_code
  if isinstance(error, LLMTimeoutError | TimeoutError):
    extra['end_reason'] = 'failed_timeout'
    return _Outcome(
      'llm.call.timeout', logging.WARNING, extra, end_reason='failed_timeout'
    )
  reason: CallEndReason = (
    'failed_provider' if isinstance(error, LLMError) else 'failed_error'
  )
  extra['end_reason'] = reason
  return _Outcome('llm.call.failed', logging.WARNING, extra, end_reason=reason)


def _call_id(request: LLMRequest) -> str:
  """The caller's `llm_call_id` when it is a 32-digit hex id, else a
  new one."""
  given = request.metadata.get('llm_call_id', '')
  return given if _CALL_ID.fullmatch(given) else uuid4().hex


def _log_ids(request: LLMRequest, call_id: str) -> dict[str, str | None]:
  """Correlation ids of one call (missing metadata is left unbound)."""
  metadata = request.metadata
  return {
    'llm_call_id': call_id,
    'debate_id': metadata.get('debate_id') or None,
    'agent_id': metadata.get('agent_id') or None,
    'intervention_id': metadata.get('intervention_id') or None,
    'round_id': metadata.get('round_number') or None,
  }


def _event_fields(
  record: CostRecord, *, estimate: Decimal, max_tokens: int | None = None
) -> dict[str, object]:
  """Diagnostic fields of a call; never any prompt or reply text."""
  fields: dict[str, object] = {
    'llm_call_id': record.call_id,
    'model': record.model,
    'provider': provider_of(record.model),
    'purpose': record.purpose,
    'agent_id': record.agent_id,
    'debate_id': record.debate_id,
    'round_number': record.round_number,
    'intervention_id': record.intervention_id,
    'prompt_tokens': record.usage.prompt_tokens,
    'completion_tokens': record.usage.completion_tokens,
    'estimated_cost_eur': format_eur(estimate),
    'cost_eur': format_eur(record.cost_eur),
    'latency_ms': record.latency_ms,
    'attempts': 1,
    'cache_hit': False,
    'accounting_status': record.accounting_status,
    'pricing_source': record.pricing_source,
  }
  if max_tokens is not None:
    fields['max_tokens'] = max_tokens
  return fields


def _elapsed_ms(started: float, now: float) -> int:
  return max(0, round((now - started) * 1000))


async def run_to_completion[T](coro: Coroutine[Any, Any, T]) -> T:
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
