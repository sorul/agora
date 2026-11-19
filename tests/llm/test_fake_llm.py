import time

import pytest
from pydantic import ValidationError

from agora.llm.fake import FakeLLM, FakeLLMExhaustedError, FakeReply
from agora.llm.ports import (
  ChatMessage,
  LLMClient,
  LLMRequest,
  StreamCompleted,
  TextDelta,
)


def make_request(text: str = 'Hola a todos') -> LLMRequest:
  return LLMRequest(
    messages=(
      ChatMessage(role='system', content='Eres un portavoz'),
      ChatMessage(role='user', content=text),
    ),
    metadata={'agent_id': 'psoe', 'purpose': 'opening'},
  )


def test_fake_llm_satisfies_the_port() -> None:
  client: LLMClient = FakeLLM(['ok'])

  assert client is not None


def test_request_requires_messages_and_valid_role() -> None:
  with pytest.raises(ValidationError):
    LLMRequest(messages=())
  with pytest.raises(ValidationError):
    ChatMessage.model_validate({'role': 'tool', 'content': 'x'})


async def test_complete_returns_scripted_responses_in_order() -> None:
  llm = FakeLLM(['primera respuesta', 'segunda'])

  first = await llm.complete(make_request())
  second = await llm.complete(make_request())

  assert first.content == 'primera respuesta'
  assert second.content == 'segunda'
  assert first.model == 'fake-llm'


async def test_complete_reports_word_based_usage() -> None:
  llm = FakeLLM(['uno dos tres'])

  response = await llm.complete(make_request('Hola a todos'))

  assert response.usage is not None
  assert response.usage.prompt_tokens == 6
  assert response.usage.completion_tokens == 3
  assert response.usage.total_tokens == 9


async def test_records_received_requests() -> None:
  llm = FakeLLM(['a'])
  request = make_request()

  await llm.complete(request)

  assert llm.requests == [request]


async def test_responder_is_used_after_script() -> None:
  llm = FakeLLM(
    ['guion'],
    responder=lambda request: f'eco: {request.messages[-1].content}',
  )

  scripted = await llm.complete(make_request())
  echoed = await llm.complete(make_request('otra'))

  assert scripted.content == 'guion'
  assert echoed.content == 'eco: otra'


async def test_exhausted_script_raises_clear_error() -> None:
  llm = FakeLLM(['solo una'])
  await llm.complete(make_request())

  with pytest.raises(FakeLLMExhaustedError, match='no scripted response'):
    await llm.complete(make_request())


async def test_stream_reassembles_to_complete_content() -> None:
  content = '  Buenas tardes,\n señorías.  Empiezo ya. '
  streaming = FakeLLM([content])
  completing = FakeLLM([content])

  events = [event async for event in streaming.stream(make_request())]
  completed = await completing.complete(make_request())

  deltas = [event for event in events if isinstance(event, TextDelta)]
  assert len(deltas) > 1
  assert ''.join(delta.text for delta in deltas) == completed.content
  final = events[-1]
  assert isinstance(final, StreamCompleted)
  assert final.response == completed
  assert all(not isinstance(event, StreamCompleted) for event in events[:-1])


async def test_stream_of_empty_content_only_completes() -> None:
  llm = FakeLLM([''])

  events = [event async for event in llm.stream(make_request())]

  assert len(events) == 1
  assert isinstance(events[0], StreamCompleted)
  usage = events[0].response.usage
  assert usage is not None
  assert usage.completion_tokens == 0


async def test_can_omit_usage() -> None:
  llm = FakeLLM(['uno dos'], report_usage=False)

  response = await llm.complete(make_request())

  assert response.usage is None


async def test_stream_delay_between_chunks() -> None:
  llm = FakeLLM(['uno dos tres'], chunk_delay_seconds=0.02)

  started = time.monotonic()
  events = [event async for event in llm.stream(make_request())]

  assert len(events) == 4
  assert time.monotonic() - started >= 0.05


async def test_fixed_size_chunks_may_split_words() -> None:
  llm = FakeLLM(['Hola mundo'], chunk_chars=3)

  events = [e async for e in llm.stream(make_request())]

  texts = [e.text for e in events if isinstance(e, TextDelta)]
  assert texts == ['Hol', 'a m', 'und', 'o']


async def test_finish_reason_defaults_to_stop() -> None:
  llm = FakeLLM(['uno', 'dos'])

  completed = await llm.complete(make_request())
  events = [e async for e in llm.stream(make_request())]

  assert completed.finish_reason == 'stop'
  final = events[-1]
  assert isinstance(final, StreamCompleted)
  assert final.response.finish_reason == 'stop'


async def test_scripted_reply_can_force_a_length_cut() -> None:
  llm = FakeLLM([FakeReply('{"claims": [', finish_reason='length'), 'ok'])

  cut = await llm.complete(make_request())
  whole = await llm.complete(make_request())

  assert cut.content == '{"claims": ['
  assert cut.finish_reason == 'length'
  assert whole.finish_reason == 'stop'


async def test_responder_replies_use_the_default_finish_reason() -> None:
  llm = FakeLLM(responder=lambda _: 'hola', finish_reason='length')

  events = [e async for e in llm.stream(make_request())]

  final = events[-1]
  assert isinstance(final, StreamCompleted)
  assert final.response.finish_reason == 'length'


async def test_scripted_reply_finishes_normally_by_default() -> None:
  llm = FakeLLM([FakeReply('hola')])

  response = await llm.complete(make_request())

  assert FakeReply('hola').finish_reason == 'stop'
  assert response.finish_reason == 'stop'
