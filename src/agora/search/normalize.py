"""Raw provider results to validated, sanitized `ExternalSource`s."""

from collections.abc import Iterable, Mapping
from datetime import datetime
from urllib.parse import urlsplit

from agora.search.classify import classify_source, publisher_for
from agora.search.models import ExternalSource, RawSearchResult
from agora.search.sanitize import clean_text
from agora.search.urls import InvalidSourceUrlError, canonical_url, source_id

MAX_TITLE_CHARS = 300
MAX_PUBLISHER_CHARS = 200


def normalize_results(
  raw: Iterable[RawSearchResult],
  *,
  provider: str,
  query_hash: str,
  retrieved_at: datetime,
  max_results: int,
  max_excerpt_chars: int,
  party_domains: Mapping[str, str] | None = None,
) -> tuple[list[ExternalSource], int]:
  """At most `max_results` sources (duplicates of one canonical URL
  merged) and the number of results dropped for an invalid URL.
  Metadata the provider omitted stays empty."""
  sources: list[ExternalSource] = []
  seen: set[str] = set()
  dropped = 0
  for result in raw:
    if len(sources) >= max_results:
      break
    try:
      url = canonical_url(result.url)
    except InvalidSourceUrlError:
      dropped += 1
      continue
    sid = source_id(url)
    if sid in seen:
      continue
    seen.add(sid)
    title = clean_text(result.title or '', MAX_TITLE_CHARS) or None
    publisher = clean_text(
      publisher_for(urlsplit(url).hostname or '', result.publisher),
      MAX_PUBLISHER_CHARS,
    )
    sources.append(
      ExternalSource(
        source_id=sid,
        url=url,
        title=title,
        publisher=publisher,
        published_date=result.date,
        last_updated=result.last_updated,
        retrieved_at=retrieved_at,
        excerpt=clean_text(result.snippet or '', max_excerpt_chars),
        source_kind=classify_source(url, party_domains),
        provider=provider,
        query_hash=query_hash,
      )
    )
  return sources, dropped
