"""The adapter of a disabled search capability (`search_provider=none`).

It is the only adapter built when no provider is configured: it has no
code path to the network, an unknown price, and refuses every request
at the adapter boundary.
"""

from agora.knowledge.errors import ExternalSourceDisabledError
from agora.search.models import RawSearchResult, SearchBilling


class DisabledSearchProvider:
  name = 'none'
  ledger_model = 'none/search'
  enabled = False
  billing = SearchBilling(price_usd_per_request=None)

  async def search(
    self,
    query: str,
    *,
    max_results: int,
    language: str | None,
    country: str | None,
  ) -> list[RawSearchResult]:
    raise ExternalSourceDisabledError(
      'web search is disabled: no search provider is configured'
    )
