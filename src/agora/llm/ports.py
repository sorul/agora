"""Provider-agnostic LLM port. Debate logic depends only on this module."""

from collections.abc import AsyncIterator
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from agora.billing.models import TokenUsage

Role = Literal['system', 'user', 'assistant']
# Hidden reasoning a model may spend before answering; `None` = not sent.
ReasoningEffort = Literal['low', 'medium', 'high']


class ChatMessage(BaseModel):
  model_config = ConfigDict(frozen=True)

  role: Role
  content: str


class LLMRequest(BaseModel):
  """A chat completion request.

  `metadata` carries attribution such as `agent_id` or `purpose`, used by
  the cost gateway to account for spend. `reasoning_effort` is forwarded
  only when set; adapters without reasoning support ignore it.
  """

  model_config = ConfigDict(frozen=True)

  messages: Annotated[tuple[ChatMessage, ...], Field(min_length=1)]
  model: str | None = None
  max_tokens: Annotated[int, Field(ge=1)] | None = None
  temperature: Annotated[float, Field(ge=0, le=2)] | None = None
  reasoning_effort: ReasoningEffort | None = None
  metadata: dict[str, str] = Field(default_factory=dict)


class LLMResponse(BaseModel):
  """A completed generation. `usage` is `None` when the provider did not
  report token usage; the cost layer then records its estimate.

  `finish_reason` is normalized by the adapter: `'stop'` for a natural
  end, `'length'` when the provider cut the output at `max_tokens`, any
  other provider reason as given, or `None` when none was reported."""

  model_config = ConfigDict(frozen=True)

  content: str
  model: str
  usage: TokenUsage | None
  finish_reason: str | None = None


class TextDelta(BaseModel):
  """A chunk of generated text."""

  model_config = ConfigDict(frozen=True)

  text: str


class StreamCompleted(BaseModel):
  """Final stream event, carrying the full response and its usage."""

  model_config = ConfigDict(frozen=True)

  response: LLMResponse


StreamEvent = TextDelta | StreamCompleted


class LLMClient(Protocol):
  """Outbound port for chat-completion providers."""

  async def complete(self, request: LLMRequest) -> LLMResponse: ...

  def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    """Yield text deltas; the last event is always `StreamCompleted`."""
    ...
