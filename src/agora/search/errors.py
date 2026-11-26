"""Typed errors of the external search feature.

The source-policy refusal is the single `ExternalSourceDisabledError` of
`agora.knowledge.errors` (re-exported here): a disabled capability or a
debate without web search raises it at the service and at the adapter.
Budget refusals are the billing `BudgetExceededError`.
"""

from typing import Literal

from agora.knowledge.errors import ExternalSourceDisabledError

__all__ = [
  'ExternalSourceDisabledError',
  'SearchCancelledError',
  'SearchError',
  'SearchLimitError',
  'SearchProviderError',
  'SearchTimeoutError',
]

LimitScope = Literal['debate', 'intervention']


class SearchError(Exception):
  """A search request failed; never replaced by fabricated results.

  `code` is a short, safe diagnostic (never the provider's message,
  which may echo request details)."""

  code = 'search_error'
  retryable = False


class SearchTimeoutError(SearchError):
  """The provider did not answer in time (retryable)."""

  code = 'timeout'
  retryable = True


class SearchProviderError(SearchError):
  """The provider answered with an error. `retryable` for transient
  failures (rate limits, 5xx); definitive ones (bad request,
  authentication) are not retried."""

  code = 'provider_error'

  def __init__(
    self,
    message: str = '',
    *,
    retryable: bool = False,
    status_code: int | None = None,
  ) -> None:
    super().__init__(message)
    self.retryable = retryable
    self.status_code = status_code


class SearchCancelledError(SearchError):
  """The provider aborted the request itself (not retried). An
  `asyncio.CancelledError` of the caller is never wrapped: it
  propagates unchanged."""

  code = 'cancelled'


class SearchLimitError(SearchError):
  """A search limit of the debate or of one intervention/claim was
  reached; no request was made."""

  code = 'limit_reached'

  def __init__(self, scope: LimitScope, limit: int) -> None:
    super().__init__(f'{scope} search limit reached ({limit})')
    self.scope: LimitScope = scope
    self.limit = limit
