"""Structured `llm.call.*` events emitted by the metered client."""

import asyncio
import logging
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from decimal import Decimal

import pytest

from agora.billing.attribution import (
  COORDINATOR_AGENT_ID,
  KNOWN_PURPOSES,
  PURPOSE_COORDINATION,
  PURPOSE_SUMMARY,
  SUMMARIZER_AGENT_ID,
  is_system_agent,
)
from agora.billing.budget import BudgetGuard
from agora.llm.errors import LLMProviderError, LLMTimeoutError
from agora.llm.fake import FakeLLM
from agora.llm.ports import LLMRequest, LLMResponse, StreamEvent
from agora.observability.context import bind_log_context, current_log_context
from agora.observability.llm import LLM_LOGGER_NAME, provider_of
from tests.billing.test_metered import (
  MemoryCosts,
  ScriptedStreamLLM,
  make_client,
  make_request,
  run_until_tokens,
)

SECRET = 'sk-proj-ABCDEFGHIJKLMNOPQRSTUVWX'


@dataclass(frozen=True)
class Captured:
  event: str
  level: int
  fields: dict[str, object]
  context: dict[str, str]
  message: str


class CaptureHandler(logging.Handler):
  def __init__(self) -> None:
    super().__init__(logging.DEBUG)
    self.items: list[Captured] = []

  def emit(self, record: logging.LogRecord) -> None:
    self.items.append(
      Captured(
        event=str(getattr(record, 'event', '')),
        level=record.levelno,
        fields=dict(vars(record)),
        context=current_log_context(),
        message=record.getMessage(),
      )
    )

  def events(self) -> list[str]:
    return [item.event for item in self.items]

  def last(self, event: str) -> Captured:
    return next(i for i in reversed(self.items) if i.event == event)


@pytest.fixture
def captured() -> Iterator[CaptureHandler]:
  handler = CaptureHandler()
  logger = logging.getLogger(LLM_LOGGER_NAME)
  previous = logger.level
  logger.setLevel(logging.DEBUG)
  logger.addHandler(handler)
  try:
    yield handler
  finally:
    logger.removeHandler(handler)
    logger.setLevel(previous)


def test_provider_comes_from_the_litellm_prefix() -> None:
  assert provider_of('gemini/gemini-flash-latest') == 'gemini'
  assert provider_of('fake/debate') == 'fake'
  assert provider_of('gpt-4o') == 'unknown'
  assert provider_of('/odd') == 'unknown'


async def test_completed_call_logs_started_and_completed(
  captured: CaptureHandler,
) -> None:
  costs = MemoryCosts()
  client = make_client(FakeLLM(['uno dos tres']), costs=costs)

  await client.complete(make_request())

  [record] = costs.records
  assert captured.events() == ['llm.call.started', 'llm.call.completed']
  done = captured.last('llm.call.completed')
  assert done.level == logging.INFO
  assert done.fields['llm_call_id'] == record.call_id
  assert done.context['llm_call_id'] == record.call_id
  assert done.context['debate_id'] == 'd-1'
  assert done.context['agent_id'] == 'pfn'
  assert done.context['intervention_id'] == 'i-7'
  assert done.fields['model'] == 'fake/debate'
  assert done.fields['provider'] == 'fake'
  assert done.fields['purpose'] == 'intervention'
  assert done.fields['agent_id'] == 'pfn'
  assert done.fields['debate_id'] == 'd-1'
  assert done.fields['prompt_tokens'] == 4
  assert done.fields['completion_tokens'] == 3
  assert done.fields['estimated_cost_eur'] == '0.0012'
  assert done.fields['cost_eur'] == '0.0005'
  assert done.fields['accounting_status'] == 'actual'
  assert done.fields['attempts'] == 1
  assert done.fields['cache_hit'] is False
  assert done.fields['latency_ms'] == 0
  assert record.latency_ms == 0
  started = captured.last('llm.call.started')
  assert started.context['llm_call_id'] == record.call_id
  assert started.fields['accounting_status'] == 'pending'


async def test_call_context_is_restored_after_the_call(
  captured: CaptureHandler,
) -> None:
  client = make_client(FakeLLM(['ok']))

  with bind_log_context(request_id='r-1'):
    await client.complete(make_request())
    after = current_log_context()

  assert after == {'request_id': 'r-1'}
  assert captured.last('llm.call.completed').context['request_id'] == 'r-1'


async def test_latency_uses_the_injected_monotonic_clock() -> None:
  ticks = iter([10.0, 10.25])
  costs = MemoryCosts()
  client = make_client(
    FakeLLM(['ok']), costs=costs, monotonic=lambda: next(ticks)
  )

  await client.complete(make_request())

  assert costs.records[0].latency_ms == 250


async def test_events_never_carry_prompt_text_or_secrets(
  captured: CaptureHandler,
) -> None:
  client = make_client(FakeLLM([f'respuesta {SECRET}']))
  request = make_request()
  request = request.model_copy(
    update={
      'messages': (
        request.messages[0].model_copy(
          update={'content': f'texto secreto {SECRET}'}
        ),
      )
    }
  )

  await client.complete(request)

  for item in captured.items:
    dumped = repr(item.fields) + item.message
    assert SECRET not in dumped
    assert 'texto secreto' not in dumped
    assert 'respuesta' not in dumped


async def test_failure_logs_the_error_type_only(
  captured: CaptureHandler,
) -> None:
  class FailingLLM:
    async def complete(self, request: LLMRequest) -> LLMResponse:
      raise LLMProviderError(
        f'boom {SECRET}', model='m', provider_error='APIError', status_code=500
      )

    async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
      raise NotImplementedError
      yield  # pragma: no cover

  client = make_client(FailingLLM())

  with pytest.raises(LLMProviderError):
    await client.complete(make_request())

  failed = captured.last('llm.call.failed')
  assert failed.level == logging.WARNING
  assert failed.fields['error_type'] == 'LLMProviderError'
  assert failed.fields['provider_error'] == 'APIError'
  assert failed.fields['status_code'] == 500
  assert failed.fields['accounting_status'] == 'incomplete'
  assert SECRET not in repr(failed.fields) + failed.message


async def test_timeout_logs_a_timeout_event(captured: CaptureHandler) -> None:
  class TimeoutLLM:
    async def complete(self, request: LLMRequest) -> LLMResponse:
      raise LLMTimeoutError('timeout', model='m')

    async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
      raise LLMTimeoutError('timeout', model='m')
      yield  # pragma: no cover

  client = make_client(TimeoutLLM())

  with pytest.raises(LLMTimeoutError):
    await client.complete(make_request())
  with pytest.raises(LLMTimeoutError):
    async for _ in client.stream(make_request()):
      pass

  timeouts = [i for i in captured.items if i.event == 'llm.call.timeout']
  assert len(timeouts) == 2
  assert all(i.fields['accounting_status'] == 'incomplete' for i in timeouts)


async def test_cancellation_logs_cancelled_with_incomplete_status(
  captured: CaptureHandler,
) -> None:
  costs = MemoryCosts()
  inner = ScriptedStreamLLM(('Hola ',), hang=True)
  client = make_client(inner, costs=costs, budget=BudgetGuard(Decimal('1')))

  task = await run_until_tokens(client, 1)
  task.cancel()
  with pytest.raises(asyncio.CancelledError):
    await task

  [record] = costs.records
  cancelled = captured.last('llm.call.cancelled')
  assert cancelled.fields['accounting_status'] == 'incomplete'
  assert cancelled.fields['reason'] == 'cancelled'
  assert cancelled.fields['completion_tokens'] == 1
  assert cancelled.fields['llm_call_id'] == record.call_id
  assert cancelled.context['llm_call_id'] == record.call_id


async def test_closing_a_stream_early_logs_cancelled(
  captured: CaptureHandler,
) -> None:
  client = make_client(ScriptedStreamLLM(('uno ', 'dos ')))

  stream = client.stream(make_request())
  await anext(stream)
  await stream.aclose()  # type: ignore[attr-defined]

  assert captured.last('llm.call.cancelled').fields['reason'] == 'closed_early'


async def test_stream_completion_logs_completed(
  captured: CaptureHandler,
) -> None:
  client = make_client(ScriptedStreamLLM(('uno ', 'dos')))

  async for _ in client.stream(make_request()):
    pass

  assert captured.events() == ['llm.call.started', 'llm.call.completed']
  assert current_log_context() == {}


@pytest.mark.parametrize(
  ('agent_id', 'purpose'),
  [
    (COORDINATOR_AGENT_ID, PURPOSE_COORDINATION),
    (SUMMARIZER_AGENT_ID, PURPOSE_SUMMARY),
  ],
)
async def test_new_system_purposes_are_metered(
  agent_id: str, purpose: str
) -> None:
  costs = MemoryCosts()
  client = make_client(FakeLLM(['ok']), costs=costs)

  await client.complete(make_request(agent_id=agent_id, purpose=purpose))

  [record] = costs.records
  assert (record.agent_id, record.purpose) == (agent_id, purpose)
  assert purpose in KNOWN_PURPOSES
  assert is_system_agent(agent_id)
  assert not is_system_agent('pfn')


async def test_a_caller_supplied_call_id_is_used_when_well_formed() -> None:
  costs = MemoryCosts()
  client = make_client(FakeLLM(['ok', 'ok']), costs=costs)
  given = 'ab' * 16

  await client.complete(make_request(llm_call_id=given))
  await client.complete(make_request(llm_call_id='not-a-hex-id'))

  first, second = costs.records
  assert first.call_id == given
  assert second.call_id != 'not-a-hex-id' and len(second.call_id) == 32
