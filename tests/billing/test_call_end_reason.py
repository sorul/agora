"""Why each metered call ended is stored on its ledger row (brief §12).

Completed, cancelled (expected: gap web-search retry, moderator pause or
stop, superseded) and failed calls are told apart; tokens received
before a cancellation are still accounted.
"""

import asyncio
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest

from agora.billing.budget import BudgetExceededError, BudgetGuard
from agora.billing.metered import (
  call_end_reason,
  forget_cancellation,
  note_cancellation,
)
from agora.billing.models import CostRecord, TokenUsage, call_outcome
from agora.llm.errors import LLMProviderError, LLMTimeoutError
from agora.llm.fake import FakeLLM
from agora.llm.ports import LLMRequest, LLMResponse, StreamEvent, TextDelta
from tests.billing.test_metered import (
  MemoryCosts,
  ScriptedStreamLLM,
  make_client,
  make_request,
  run_until_tokens,
)
from tests.billing.test_metered_diagnostics import CaptureHandler, captured

__all__ = ['captured']


async def test_a_completed_call_ends_completed() -> None:
  costs = MemoryCosts()
  client = make_client(FakeLLM(['uno dos']), costs=costs)

  await client.complete(make_request())

  [record] = costs.records
  assert record.accounting_status == 'actual'
  assert record.end_reason == 'completed'
  assert record.outcome == 'completed'


async def test_a_gap_retry_close_is_a_cancellation_with_its_reason() -> None:
  costs = MemoryCosts()
  client = make_client(ScriptedStreamLLM(('uno ', 'dos ')), costs=costs)

  stream = client.stream(make_request())
  await anext(stream)
  with call_end_reason('cancelled_web_search_retry'):
    await stream.aclose()  # type: ignore[attr-defined]

  [record] = costs.records
  assert record.end_reason == 'cancelled_web_search_retry'
  assert record.outcome == 'cancelled'
  # Tokens received before the close are still accounted.
  assert record.accounting_status == 'incomplete'
  assert record.usage == TokenUsage(prompt_tokens=4, completion_tokens=1)


async def test_an_unexplained_early_close_keeps_closed_early() -> None:
  costs = MemoryCosts()
  client = make_client(ScriptedStreamLLM(('uno ', 'dos ')), costs=costs)

  stream = client.stream(make_request())
  await anext(stream)
  await stream.aclose()  # type: ignore[attr-defined]

  [record] = costs.records
  assert record.end_reason == 'cancelled_closed_early'


@pytest.mark.parametrize(
  ('noted', 'expected'),
  [
    ('moderator_pause', 'cancelled_moderator_pause'),
    ('moderator_stop', 'cancelled_moderator_stop'),
    ('moderator_message', 'cancelled_moderator_message'),
    (None, 'cancelled'),
  ],
)
async def test_a_cancelled_task_ends_with_the_noted_reason(
  noted: str | None, expected: str
) -> None:
  costs = MemoryCosts()
  client = make_client(
    ScriptedStreamLLM(('Hola ',), hang=True),
    costs=costs,
    budget=BudgetGuard(Decimal('1')),
  )
  task = await run_until_tokens(client, 1)
  if noted is not None:
    note_cancellation('d-1', noted)
  try:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
      await task
  finally:
    forget_cancellation('d-1')

  [record] = costs.records
  assert record.end_reason == expected
  assert record.outcome == 'cancelled'
  assert record.usage.completion_tokens == 1


class EndsWithoutCompletionLLM:
  """Streams one delta and ends without a completed response."""

  async def complete(self, request: LLMRequest) -> LLMResponse:
    raise NotImplementedError

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    yield TextDelta(text='uno ')


async def test_failures_are_classified() -> None:
  costs = MemoryCosts()
  for error in (
    LLMProviderError('boom', model='m', provider_error='APIError'),
    LLMTimeoutError('slow', model='m'),
    RuntimeError('bug'),
  ):
    client = make_client(ScriptedStreamLLM(('uno ',), error=error), costs=costs)
    with pytest.raises(type(error)):
      async for _ in client.stream(make_request()):
        pass
  client = make_client(EndsWithoutCompletionLLM(), costs=costs)
  async for _ in client.stream(make_request()):
    pass

  assert [r.end_reason for r in costs.records] == [
    'failed_provider',
    'failed_timeout',
    'failed_error',
    'failed_invalid_output',
  ]
  assert {r.outcome for r in costs.records} == {'failed'}


async def test_a_budget_refusal_writes_no_row_and_is_logged(
  captured: CaptureHandler,
) -> None:
  costs = MemoryCosts()
  client = make_client(
    FakeLLM(['x']), costs=costs, budget=BudgetGuard(Decimal('0'))
  )

  with pytest.raises(BudgetExceededError):
    await client.complete(make_request())

  assert costs.records == []
  refused = captured.last('llm.call.refused')
  assert refused.fields['end_reason'] == 'budget_refused'
  assert refused.fields['reason'] == 'budget_exhausted'


def test_rows_without_an_end_reason_keep_a_coarse_outcome() -> None:
  # Rows stored before migration 30.
  assert call_outcome('incomplete', None) == 'unknown'
  assert call_outcome('actual', None) == 'completed'
  assert call_outcome('pending', None) == 'pending'
  assert call_outcome('incomplete', 'interrupted') == 'failed'


def test_end_reason_defaults_to_none() -> None:
  record = CostRecord(
    debate_id='d',
    agent_id='a',
    round_number=0,
    model='m',
    usage=TokenUsage(prompt_tokens=0, completion_tokens=0),
    cost_eur=Decimal('0'),
    purpose='p',
    pricing_source='s',
  )
  assert record.end_reason is None
