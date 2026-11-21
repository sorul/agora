"""Deterministic in-memory LLM adapter for tests and offline runs."""

import asyncio
import re
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass

from agora.billing.models import TokenUsage
from agora.llm.ports import (
  LLMRequest,
  LLMResponse,
  StreamCompleted,
  StreamEvent,
  TextDelta,
)

Responder = Callable[[LLMRequest], str]
Delay = Callable[[LLMRequest], float]

# Split points where whitespace ends and a word begins; joining the parts
# restores the original text exactly.
_WORD_BOUNDARY = re.compile(r'(?<=\s)(?=\S)')


@dataclass(frozen=True)
class FakeReply:
  """A scripted reply with its own finish reason: `'stop'` (a natural
  end, like a plain string) unless given, e.g. `'length'` to simulate a
  provider cut at `max_tokens`."""

  content: str
  finish_reason: str | None = 'stop'


class FakeLLMExhaustedError(RuntimeError):
  """Raised when the fake has neither scripted responses nor a responder."""


class FakeLLM:
  """Replays scripted responses, then falls back to an optional responder.

  Token usage is approximated by whitespace-separated word counts;
  `report_usage=False` omits it, like a provider that reports none.
  `chunk_delay_seconds` paces streamed words for realistic local demos.
  Deltas are one word (plus its trailing whitespace) each, or fixed
  `chunk_chars`-character slices that may split words, as real providers
  do. Scripted responses and responders are not held to any word limit.
  Replies finish with `finish_reason` (`'stop'` by default); a scripted
  `FakeReply` carries its own. `delay_for` (seconds per request) makes
  `complete` wait before answering, e.g. to simulate a timeout.
  """

  def __init__(
    self,
    responses: Iterable[str | FakeReply] = (),
    *,
    responder: Responder | None = None,
    model: str = 'fake-llm',
    chunk_delay_seconds: float = 0.0,
    report_usage: bool = True,
    chunk_chars: int | None = None,
    finish_reason: str | None = 'stop',
    delay_for: Delay | None = None,
  ) -> None:
    if chunk_chars is not None and chunk_chars < 1:
      raise ValueError('chunk_chars must be at least 1')
    self._chunk_chars = chunk_chars
    self._script: deque[str | FakeReply] = deque(responses)
    self._finish_reason = finish_reason
    self._responder = responder
    self._model = model
    self._chunk_delay = chunk_delay_seconds
    self._report_usage = report_usage
    self._delay_for = delay_for
    self.requests: list[LLMRequest] = []

  async def complete(self, request: LLMRequest) -> LLMResponse:
    self.requests.append(request)
    delay = 0.0 if self._delay_for is None else self._delay_for(request)
    if delay > 0:
      await asyncio.sleep(delay)
    return self._respond(request)

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    self.requests.append(request)
    response = self._respond(request)
    for part in self._chunks(response.content):
      if part:
        if self._chunk_delay > 0:
          await asyncio.sleep(self._chunk_delay)
        yield TextDelta(text=part)
    yield StreamCompleted(response=response)

  def _chunks(self, content: str) -> list[str]:
    if self._chunk_chars is None:
      return _WORD_BOUNDARY.split(content)
    size = self._chunk_chars
    return [content[i : i + size] for i in range(0, len(content), size)]

  def _respond(self, request: LLMRequest) -> LLMResponse:
    reply = self._next_reply(request)
    content = reply.content
    prompt_tokens = sum(len(m.content.split()) for m in request.messages)
    usage = TokenUsage(
      prompt_tokens=prompt_tokens,
      completion_tokens=len(content.split()),
    )
    return LLMResponse(
      content=content,
      model=request.model or self._model,
      usage=usage if self._report_usage else None,
      finish_reason=reply.finish_reason,
    )

  def _next_reply(self, request: LLMRequest) -> FakeReply:
    if self._script:
      item = self._script.popleft()
      if isinstance(item, FakeReply):
        return item
      return FakeReply(item, self._finish_reason)
    if self._responder is not None:
      return FakeReply(self._responder(request), self._finish_reason)
    raise FakeLLMExhaustedError(
      f'FakeLLM has no scripted response left for request #{len(self.requests)}'
    )
