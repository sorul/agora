"""Deterministic in-memory LLM adapter for tests and offline runs."""

import asyncio
import re
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable

from agora.billing.models import TokenUsage
from agora.llm.ports import (
  LLMRequest,
  LLMResponse,
  StreamCompleted,
  StreamEvent,
  TextDelta,
)

Responder = Callable[[LLMRequest], str]

# Split points where whitespace ends and a word begins; joining the parts
# restores the original text exactly.
_WORD_BOUNDARY = re.compile(r'(?<=\s)(?=\S)')


class FakeLLMExhaustedError(RuntimeError):
  """Raised when the fake has neither scripted responses nor a responder."""


class FakeLLM:
  """Replays scripted responses, then falls back to an optional responder.

  Token usage is approximated by whitespace-separated word counts;
  `report_usage=False` omits it, like a provider that reports none.
  `chunk_delay_seconds` paces streamed words for realistic local demos.
  """

  def __init__(
    self,
    responses: Iterable[str] = (),
    *,
    responder: Responder | None = None,
    model: str = 'fake-llm',
    chunk_delay_seconds: float = 0.0,
    report_usage: bool = True,
  ) -> None:
    self._script: deque[str] = deque(responses)
    self._responder = responder
    self._model = model
    self._chunk_delay = chunk_delay_seconds
    self._report_usage = report_usage
    self.requests: list[LLMRequest] = []

  async def complete(self, request: LLMRequest) -> LLMResponse:
    self.requests.append(request)
    return self._respond(request)

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    self.requests.append(request)
    response = self._respond(request)
    for part in _WORD_BOUNDARY.split(response.content):
      if part:
        if self._chunk_delay > 0:
          await asyncio.sleep(self._chunk_delay)
        yield TextDelta(text=part)
    yield StreamCompleted(response=response)

  def _respond(self, request: LLMRequest) -> LLMResponse:
    content = self._next_content(request)
    prompt_tokens = sum(len(m.content.split()) for m in request.messages)
    usage = TokenUsage(
      prompt_tokens=prompt_tokens,
      completion_tokens=len(content.split()),
    )
    return LLMResponse(
      content=content,
      model=request.model or self._model,
      usage=usage if self._report_usage else None,
    )

  def _next_content(self, request: LLMRequest) -> str:
    if self._script:
      return self._script.popleft()
    if self._responder is not None:
      return self._responder(request)
    raise FakeLLMExhaustedError(
      f'FakeLLM has no scripted response left for request #{len(self.requests)}'
    )
