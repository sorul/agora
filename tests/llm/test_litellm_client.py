import asyncio
import logging
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from litellm.types.utils import (
  Choices,
  Delta,
  Message,
  ModelResponse,
  ModelResponseStream,
  StreamingChoices,
  Usage,
)

from agora.billing.models import TokenUsage
from agora.llm.errors import (
  LLMAuthenticationError,
  LLMError,
  LLMProviderError,
  LLMRateLimitError,
  LLMTimeoutError,
)
from agora.llm.litellm_client import LiteLLMClient
from agora.llm.litellm_support import litellm
from agora.llm.ports import (
  ChatMessage,
  LLMClient,
  LLMRequest,
  StreamCompleted,
  TextDelta,
)

SECRET = 'sk-test-SECRET-123'


def make_request(**overrides: object) -> LLMRequest:
  data: dict[str, object] = {
    'messages': (
      ChatMessage(role='system', content='Eres un portavoz ficticio'),
      ChatMessage(role='user', content='Abre el debate'),
    ),
    'max_tokens': 50,
  }
  data.update(overrides)
  return LLMRequest.model_validate(data)


def make_client() -> LiteLLMClient:
  return LiteLLMClient(
    default_model='openai/default', timeout_seconds=12.5, temperature=0.4
  )


class FakeStream:
  def __init__(self, chunks: list[Any], *, hang: bool = False) -> None:
    self._chunks = chunks
    self._hang = hang
    self.closed = False

  def __aiter__(self) -> AsyncIterator[Any]:
    return self._iterate()

  async def _iterate(self) -> AsyncIterator[Any]:
    for chunk in self._chunks:
      yield chunk
    if self._hang:
      await asyncio.Event().wait()

  async def aclose(self) -> None:
    self.closed = True


def chunk(
  text: str | None, finish_reason: str | None = None
) -> ModelResponseStream:
  return ModelResponseStream(
    model='openai/default',
    choices=[
      StreamingChoices(delta=Delta(content=text), finish_reason=finish_reason)
    ],
  )


def usage_chunk(prompt: int, completion: int) -> ModelResponseStream:
  final = ModelResponseStream(model='openai/default', choices=[])
  final.usage = Usage(prompt_tokens=prompt, completion_tokens=completion)
  return final


class Recorder:
  def __init__(self, result: Any) -> None:
    self.result = result
    self.calls: list[dict[str, Any]] = []

  async def __call__(self, **kwargs: Any) -> Any:
    self.calls.append(kwargs)
    if isinstance(self.result, BaseException):
      raise self.result
    return self.result


def test_satisfies_port() -> None:
  client: LLMClient = make_client()

  assert client is not None


async def test_complete_returns_content_and_usage(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  recorder = Recorder(
    ModelResponse(
      model='openai/default',
      choices=[Choices(message=Message(content='Hola', role='assistant'))],
      usage=Usage(prompt_tokens=7, completion_tokens=2),
    )
  )
  monkeypatch.setattr(litellm, 'acompletion', recorder)

  response = await make_client().complete(make_request())

  assert response.content == 'Hola'
  assert response.model == 'openai/default'
  assert response.usage == TokenUsage(prompt_tokens=7, completion_tokens=2)
  [call] = recorder.calls
  assert call['model'] == 'openai/default'
  assert call['timeout'] == 12.5
  assert call['max_tokens'] == 50
  assert call['temperature'] == 0.4
  assert call['messages'] == [
    {'role': 'system', 'content': 'Eres un portavoz ficticio'},
    {'role': 'user', 'content': 'Abre el debate'},
  ]
  assert not call.get('stream')


async def test_request_model_and_temperature_override_defaults(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  recorder = Recorder(
    ModelResponse(
      model='anthropic/other',
      choices=[Choices(message=Message(content='x', role='assistant'))],
    )
  )
  monkeypatch.setattr(litellm, 'acompletion', recorder)

  await make_client().complete(
    make_request(model='anthropic/other', temperature=1.1)
  )

  assert recorder.calls[0]['model'] == 'anthropic/other'
  assert recorder.calls[0]['temperature'] == 1.1


def test_reasoning_effort_is_sent_only_when_set() -> None:
  client = make_client()

  with_effort = client._kwargs(
    make_request(reasoning_effort='low'), 'gemini/gemini-flash-latest'
  )
  without = client._kwargs(make_request(), 'openai/default')

  assert with_effort['reasoning_effort'] == 'low'
  assert 'reasoning_effort' not in without


def test_reasoning_effort_passes_through_the_metered_copy() -> None:
  request = make_request(reasoning_effort='high')

  copied = request.model_copy(update={'model': 'm', 'max_tokens': 9})

  assert copied.reasoning_effort == 'high'


async def test_missing_usage_becomes_none(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(
    litellm,
    'acompletion',
    Recorder(
      ModelResponse(
        model='openai/default',
        choices=[Choices(message=Message(content=None, role='assistant'))],
      )
    ),
  )

  response = await make_client().complete(make_request())

  assert response.usage is None
  assert response.content == ''


async def test_stream_yields_deltas_then_completion_with_usage(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  stream = FakeStream(
    [chunk('Buenas '), chunk(None), chunk('tardes'), usage_chunk(5, 2)]
  )
  recorder = Recorder(stream)
  monkeypatch.setattr(litellm, 'acompletion', recorder)

  events = [e async for e in make_client().stream(make_request())]

  assert events[:2] == [TextDelta(text='Buenas '), TextDelta(text='tardes')]
  final = events[-1]
  assert isinstance(final, StreamCompleted)
  assert final.response.content == 'Buenas tardes'
  assert final.response.usage == TokenUsage(
    prompt_tokens=5, completion_tokens=2
  )
  assert len(events) == 3
  assert recorder.calls[0]['stream'] is True
  assert recorder.calls[0]['stream_options'] == {'include_usage': True}
  assert stream.closed is True


async def test_stream_without_usage_completes_with_none(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(
    litellm, 'acompletion', Recorder(FakeStream([chunk('Hola')]))
  )

  events = [e async for e in make_client().stream(make_request())]

  final = events[-1]
  assert isinstance(final, StreamCompleted)
  assert final.response.usage is None


async def test_cancellation_propagates_and_closes_stream(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  stream = FakeStream([chunk('Hola ')], hang=True)
  monkeypatch.setattr(litellm, 'acompletion', Recorder(stream))
  started = asyncio.Event()

  async def consume() -> None:
    async for _ in make_client().stream(make_request()):
      started.set()

  task = asyncio.create_task(consume())
  await started.wait()
  task.cancel()
  with pytest.raises(asyncio.CancelledError):
    await task

  assert stream.closed is True


def provider_errors() -> list[tuple[BaseException, type[LLMError]]]:
  message = f'bad key {SECRET}'
  return [
    (
      litellm.exceptions.Timeout(message, 'openai/default', 'openai'),
      LLMTimeoutError,
    ),
    (TimeoutError(message), LLMTimeoutError),
    (
      litellm.exceptions.AuthenticationError(message, 'openai', 'm'),
      LLMAuthenticationError,
    ),
    (
      litellm.exceptions.RateLimitError(message, 'openai', 'm'),
      LLMRateLimitError,
    ),
    (
      litellm.exceptions.APIError(500, message, 'openai', 'm'),
      LLMProviderError,
    ),
    (
      litellm.exceptions.APIConnectionError(message, 'openai', 'm'),
      LLMProviderError,
    ),
    (RuntimeError(message), LLMProviderError),
  ]


@pytest.mark.parametrize(('raised', 'expected'), provider_errors())
async def test_maps_provider_errors_without_leaking_secrets(
  monkeypatch: pytest.MonkeyPatch,
  caplog: pytest.LogCaptureFixture,
  raised: BaseException,
  expected: type[LLMError],
) -> None:
  caplog.set_level(logging.DEBUG)
  monkeypatch.setattr(litellm, 'acompletion', Recorder(raised))

  with pytest.raises(expected) as caught:
    await make_client().complete(make_request())

  assert SECRET not in str(caught.value)
  assert SECRET not in repr(caught.value)
  assert caught.value.__cause__ is None
  assert caught.value.__suppress_context__ is True
  assert caught.value.model == 'openai/default'
  assert SECRET not in caplog.text


async def test_maps_errors_raised_mid_stream(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  class FailingStream(FakeStream):
    async def _iterate(self) -> AsyncIterator[Any]:
      yield chunk('Hola')
      raise litellm.exceptions.RateLimitError(SECRET, 'openai', 'm')

  stream = FailingStream([])
  monkeypatch.setattr(litellm, 'acompletion', Recorder(stream))

  with pytest.raises(LLMRateLimitError) as caught:
    async for _ in make_client().stream(make_request()):
      pass

  assert SECRET not in str(caught.value)
  assert stream.closed is True


async def test_maps_errors_when_opening_stream(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(
    litellm,
    'acompletion',
    Recorder(litellm.exceptions.AuthenticationError(SECRET, 'openai', 'm')),
  )

  with pytest.raises(LLMAuthenticationError):
    async for _ in make_client().stream(make_request()):
      pass


async def test_stream_captures_the_last_finish_reason(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  stream = FakeStream(
    [chunk('{"claims": ['), chunk(None, 'length'), usage_chunk(5, 2)]
  )
  monkeypatch.setattr(litellm, 'acompletion', Recorder(stream))

  events = [e async for e in make_client().stream(make_request())]

  final = events[-1]
  assert isinstance(final, StreamCompleted)
  assert final.response.finish_reason == 'length'


async def test_stream_without_finish_reason_completes_with_none(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(
    litellm, 'acompletion', Recorder(FakeStream([chunk('Hola')]))
  )

  events = [e async for e in make_client().stream(make_request())]

  final = events[-1]
  assert isinstance(final, StreamCompleted)
  assert final.response.finish_reason is None


@pytest.mark.parametrize(
  ('raw', 'expected'),
  [
    ('stop', 'stop'),
    ('length', 'length'),
    ('MAX_TOKENS', 'length'),
    ('max_tokens', 'length'),
    ('content_filter', 'content_filter'),
    (None, None),
  ],
)
async def test_complete_normalizes_the_finish_reason(
  monkeypatch: pytest.MonkeyPatch, raw: str | None, expected: str | None
) -> None:
  # Raw provider spellings arrive on duck-typed objects; litellm already
  # maps Gemini's MAX_TOKENS to `length`, the adapter double-checks.
  message = SimpleNamespace(content='{"claims": [')
  response = SimpleNamespace(
    model='gemini/x',
    choices=[SimpleNamespace(message=message, finish_reason=raw)],
    usage=None,
  )
  monkeypatch.setattr(litellm, 'acompletion', Recorder(response))

  result = await make_client().complete(make_request())

  assert result.finish_reason == expected


async def test_complete_reads_litellm_choices_finish_reason(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  recorder = Recorder(
    ModelResponse(
      model='openai/default',
      choices=[
        Choices(
          message=Message(content='Hola', role='assistant'),
          finish_reason='length',
        )
      ],
    )
  )
  monkeypatch.setattr(litellm, 'acompletion', recorder)

  result = await make_client().complete(make_request())

  assert result.finish_reason == 'length'


def test_module_keeps_litellm_quiet() -> None:
  assert litellm.suppress_debug_info is True
  assert litellm.turn_off_message_logging is True
