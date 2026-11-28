"""Ports of the external search feature.

`SearchProvider` is the provider-independent adapter boundary: it takes
only a bounded query string (never conversation history or local
document contents) and returns raw results with the provider's own
excerpts. Adapters never download pages or files.
"""

from typing import Protocol

from agora.search.models import (
  ExternalSource,
  RawSearchResult,
  SearchBilling,
  SearchRecord,
)


class SearchProvider(Protocol):
  """A web search adapter.

  `name` identifies it in the ledger and the source rows; `ledger_model`
  is the ledger `model` of its requests (`<name>/search`, so analytics
  show the provider). `enabled` is false only for the disabled adapter.

  `search` raises `SearchTimeoutError`, `SearchProviderError` or
  `SearchCancelledError`; the caller's `asyncio.CancelledError`
  propagates unchanged.
  """

  @property
  def name(self) -> str: ...

  @property
  def ledger_model(self) -> str: ...

  @property
  def enabled(self) -> bool: ...

  @property
  def billing(self) -> SearchBilling: ...

  async def search(
    self,
    query: str,
    *,
    max_results: int,
    language: str | None,
    country: str | None,
  ) -> list[RawSearchResult]: ...


class ExternalSourceRepository(Protocol):
  """External evidence of debates, kept apart from the document corpus
  and never added to the RAG index."""

  async def save_sources(
    self, sources: list[ExternalSource], *, debate_id: str
  ) -> list[ExternalSource]:
    """Insert the sources not stored yet for the debate (the first
    retrieval of a source is the evidence kept) and return the stored
    version of each, in the given order."""
    ...

  async def add_search(self, record: SearchRecord) -> None: ...

  async def list_sources(self, debate_id: str) -> list[ExternalSource]: ...

  async def get_sources(
    self, debate_id: str, source_ids: list[str]
  ) -> list[ExternalSource]:
    """The stored sources of `source_ids`, in that order (unknown ids
    are skipped)."""
    ...

  async def list_searches(self, debate_id: str) -> list[SearchRecord]: ...

  async def completed_search(
    self, debate_id: str, query_hash: str
  ) -> SearchRecord | None:
    """The first completed search of the debate with this query hash."""
    ...

  async def count_searches(
    self, debate_id: str, *, scope: str | None = None
  ) -> int:
    """Launched searches (any status), optionally of one scope."""
    ...
