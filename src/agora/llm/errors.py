"""Provider-agnostic LLM errors raised by `LLMClient` adapters.

Messages carry only safe diagnostics (model, provider error class, HTTP
status). Provider messages are never copied because they may echo request
details or credentials.
"""


class LLMError(Exception):
  """Base class of every LLM adapter failure."""

  def __init__(
    self,
    message: str,
    *,
    model: str,
    provider_error: str | None = None,
    status_code: int | None = None,
  ) -> None:
    super().__init__(message)
    self.model = model
    self.provider_error = provider_error
    self.status_code = status_code


class LLMTimeoutError(LLMError):
  """The provider did not answer within the configured timeout."""


class LLMProviderError(LLMError):
  """The provider failed or returned an unexpected error."""


class LLMAuthenticationError(LLMError):
  """Credentials are missing, invalid or not allowed for this model."""


class LLMRateLimitError(LLMError):
  """The provider throttled the request."""
