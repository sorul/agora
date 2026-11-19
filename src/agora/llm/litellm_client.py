"""`LLMClient` adapter for any provider supported by litellm.

Credentials are read by litellm from the environment (for example
`OPENAI_API_KEY`); this adapter never receives, logs or echoes them.
Provider exceptions are mapped to `agora.llm.errors` with the original
exception suppressed (`from None`), so tracebacks cannot leak provider
messages either. `asyncio.CancelledError` always propagates and the
underlying provider stream is closed.
"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from agora.billing.models import TokenUsage
from agora.llm.errors import (
  LLMAuthenticationError,
  LLMError,
  LLMProviderError,
  LLMRateLimitError,
  LLMTimeoutError,
)
from agora.llm.litellm_support import litellm
from agora.llm.ports import (
  LLMRequest,
  LLMResponse,
  StreamCompleted,
  StreamEvent,
  TextDelta,
)

_ERROR_TYPES: tuple[tuple[type[BaseException], type[LLMError], str], ...] = (
  (litellm.exceptions.Timeout, LLMTimeoutError, 'timed out'),
  (asyncio.TimeoutError, LLMTimeoutError, 'timed out'),
  (
    litellm.exceptions.AuthenticationError,
    LLMAuthenticationError,
    'rejected the credentials',
  ),
  (
    litellm.exceptions.PermissionDeniedError,
    LLMAuthenticationError,
    'denied permission',
  ),
  (litellm.exceptions.RateLimitError, LLMRateLimitError, 'rate limited'),
)


class LiteLLMClient:
  """Async completions and streaming through `litellm.acompletion`."""

  def __init__(
    self,
    *,
    default_model: str,
    timeout_seconds: float = 60.0,
    temperature: float | None = None,
  ) -> None:
    self.default_model = default_model
    self._timeout = timeout_seconds
    self._temperature = temperature

  async def complete(self, request: LLMRequest) -> LLMResponse:
    model = request.model or self.default_model
    try:
      response = await litellm.acompletion(**self._kwargs(request, model))
    except Exception as error:
      raise _map_error(error, model) from None
    choices = getattr(response, 'choices', None) or []
    message = getattr(choices[0], 'message', None) if choices else None
    return LLMResponse(
      content=getattr(message, 'content', None) or '',
      model=getattr(response, 'model', None) or model,
      usage=_usage(getattr(response, 'usage', None)),
      finish_reason=_finish_reason(response),
    )

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    model = request.model or self.default_model
    kwargs = self._kwargs(request, model)
    kwargs['stream'] = True
    kwargs['stream_options'] = {'include_usage': True}
    try:
      provider_stream = await litellm.acompletion(**kwargs)
    except Exception as error:
      raise _map_error(error, model) from None

    parts: list[str] = []
    usage: TokenUsage | None = None
    finish_reason: str | None = None
    try:
      chunks = aiter(provider_stream)
      while True:
        try:
          chunk = await anext(chunks)
        except StopAsyncIteration:
          break
        except Exception as error:
          raise _map_error(error, model) from None
        usage = _usage(getattr(chunk, 'usage', None)) or usage
        finish_reason = _finish_reason(chunk) or finish_reason
        text = _delta_text(chunk)
        if text:
          parts.append(text)
          yield TextDelta(text=text)
    finally:
      aclose = getattr(provider_stream, 'aclose', None)
      if aclose is not None:
        await aclose()

    yield StreamCompleted(
      response=LLMResponse(
        content=''.join(parts),
        model=model,
        usage=usage,
        finish_reason=finish_reason,
      )
    )

  def _kwargs(self, request: LLMRequest, model: str) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
      'model': model,
      'messages': [m.model_dump() for m in request.messages],
      'timeout': self._timeout,
    }
    if request.max_tokens is not None:
      kwargs['max_tokens'] = request.max_tokens
    temperature = (
      request.temperature
      if request.temperature is not None
      else self._temperature
    )
    if temperature is not None:
      kwargs['temperature'] = temperature
    if request.reasoning_effort is not None:
      kwargs['reasoning_effort'] = request.reasoning_effort
    return kwargs


def _delta_text(chunk: Any) -> str | None:
  choices = getattr(chunk, 'choices', None) or []
  if not choices:
    return None
  delta = getattr(choices[0], 'delta', None)
  content = getattr(delta, 'content', None)
  return content if isinstance(content, str) else None


# litellm already maps provider reasons to OpenAI's (Gemini `MAX_TOKENS`
# and Anthropic `max_tokens` become `length`); raw spellings are mapped
# again here in case a provider path passes them through.
_LENGTH_REASONS = frozenset({'length', 'max_tokens'})


def _finish_reason(raw: Any) -> str | None:
  """The normalized finish reason of the first choice, if reported."""
  choices = getattr(raw, 'choices', None) or []
  if not choices:
    return None
  reason = getattr(choices[0], 'finish_reason', None)
  if not isinstance(reason, str) or not reason:
    return None
  if reason.lower() in _LENGTH_REASONS:
    return 'length'
  return 'stop' if reason.lower() == 'stop' else reason


def _usage(raw: Any) -> TokenUsage | None:
  if raw is None:
    return None
  prompt = getattr(raw, 'prompt_tokens', None)
  completion = getattr(raw, 'completion_tokens', None)
  if prompt is None or completion is None:
    return None
  return TokenUsage(
    prompt_tokens=int(prompt), completion_tokens=int(completion)
  )


def _map_error(error: Exception, model: str) -> LLMError:
  provider_error = type(error).__name__
  raw_status = getattr(error, 'status_code', None)
  status = raw_status if isinstance(raw_status, int) else None
  for source, target, summary in _ERROR_TYPES:
    if isinstance(error, source):
      return target(
        f'LLM provider {summary} (model={model}, error={provider_error})',
        model=model,
        provider_error=provider_error,
        status_code=status,
      )
  return LLMProviderError(
    f'LLM provider call failed (model={model}, error={provider_error},'
    f' status={status})',
    model=model,
    provider_error=provider_error,
    status_code=status,
  )
