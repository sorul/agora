"""External search models: raw provider results, normalized external
sources, the search log and the service limits."""

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from agora.config import Settings
from agora.shared.types import UtcDatetime

SourceKind = Literal[
  'primary_source',
  'official_statistics',
  'legislation',
  'party_publication',
  'journalism',
  'opinion',
  'unknown',
]
SOURCE_KINDS: tuple[SourceKind, ...] = (
  'primary_source',
  'official_statistics',
  'legislation',
  'party_publication',
  'journalism',
  'opinion',
  'unknown',
)

SearchStatus = Literal['completed', 'failed', 'cancelled']


class RawSearchResult(BaseModel):
  """One result as a provider returns it, before validation.

  Every field but `url` is optional: a provider that does not know a
  value leaves it out and Agora never invents it (`date` is the
  publication date, `last_updated` the page's last update)."""

  model_config = ConfigDict(frozen=True)

  url: str
  title: str | None = None
  snippet: str | None = None
  date: dt.date | None = None
  last_updated: dt.date | None = None
  publisher: str | None = None


class ExternalSource(BaseModel):
  """A validated, sanitized external source kept with its debate.

  `source_id` is a stable hash of the canonical URL; `excerpt` is the
  provider's snippet, sanitized and bounded, and is untrusted data. A
  snippet alone is never sufficient evidence: callers must judge its
  relevance and provenance (see `source_kind`, which never implies the
  content is true)."""

  model_config = ConfigDict(frozen=True)

  source_id: str
  url: str
  title: str | None
  publisher: str
  published_date: dt.date | None
  last_updated: dt.date | None = None
  retrieved_at: UtcDatetime
  excerpt: str
  source_kind: SourceKind
  provider: str
  query_hash: str


ExternalMarker = Annotated[str, Field(pattern=r'^W[1-9]\d*$')]
"""Per-turn (or per-claim) marker of an external source: `W1`, `W2`…,
never confused with the local `F`/`E` markers."""


class ExternalCitation(BaseModel):
  """An external source as an intervention cited it (or a verdict used
  it), under its per-turn marker: a snapshot of the stored source, with
  `origin` always `external` so it is never mistaken for a local
  document."""

  model_config = ConfigDict(frozen=True)

  marker: ExternalMarker
  source_id: str
  url: str
  title: str | None
  publisher: str
  published_date: dt.date | None
  retrieved_at: UtcDatetime
  excerpt: str
  source_kind: SourceKind
  origin: Literal['external'] = 'external'

  @classmethod
  def of(cls, marker: str, source: ExternalSource) -> Self:
    return cls(
      marker=marker,
      source_id=source.source_id,
      url=source.url,
      title=source.title,
      publisher=source.publisher,
      published_date=source.published_date,
      retrieved_at=source.retrieved_at,
      excerpt=source.excerpt,
      source_kind=source.source_kind,
    )


class SearchRecord(BaseModel):
  """One launched search of a debate (the search log)."""

  model_config = ConfigDict(frozen=True)

  debate_id: str
  query: str
  query_hash: str
  scope: str
  agent_id: str
  provider: str
  status: SearchStatus
  result_count: int = 0
  dropped_count: int = 0
  source_ids: tuple[str, ...] = ()
  cost_call_id: str | None = None
  error: str | None = None
  created_at: UtcDatetime


@dataclass(frozen=True)
class SearchOutcome:
  """What a search returned: `cached` when an equivalent query of the
  debate already ran (no new request, no new cost); `dropped` counts the
  results refused by URL validation."""

  query: str
  sources: tuple[ExternalSource, ...]
  cached: bool
  dropped: int = 0


@dataclass(frozen=True)
class SearchBilling:
  """A provider's pricing: a fixed price per request (`None` when
  unknown: searches are then refused), and whether a request that
  failed with an error answer, or was interrupted after launch (timeout,
  cancellation), is billed."""

  price_usd_per_request: Decimal | None
  bills_failed_requests: bool = False
  bills_interrupted_requests: bool = True


@dataclass(frozen=True)
class SearchLimits:
  """Bounds of the search service (see the `search_*` settings).
  `max_per_scope` bounds one intervention or claim (the `scope`)."""

  max_per_debate: int
  max_per_scope: int
  max_results: int
  max_excerpt_chars: int
  max_query_chars: int
  timeout_seconds: float
  max_retries: int
  retry_backoff_seconds: float

  @classmethod
  def of(cls, settings: Settings) -> Self:
    return cls(
      max_per_debate=settings.search_max_per_debate,
      max_per_scope=settings.search_max_per_intervention,
      max_results=settings.search_max_results,
      max_excerpt_chars=settings.search_max_excerpt_chars,
      max_query_chars=settings.search_max_query_chars,
      timeout_seconds=settings.search_timeout_seconds,
      max_retries=settings.search_max_retries,
      retry_backoff_seconds=settings.search_retry_backoff_seconds,
    )
