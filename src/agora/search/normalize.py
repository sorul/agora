"""Raw provider results to validated, sanitized `ExternalSource`s.

Selection (brief §7): every valid result is classified first, then
results repeating the same argument (title and snippet nearly identical
to an earlier result's) are dropped, at most `MAX_OPINION_SOURCES`
opinion pieces are kept as context, and the rest is ordered by evidence
tier (official statistics, legislation and primary or academic sources
first, then journalism, unknown and party publications, opinion last),
keeping the provider's order within a tier, before the `max_results`
cut. Kinds never encode political orientation, so nothing is selected or
dropped for it; source diversity is not evidence quality, so no tier is
padded to balance another.
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import datetime
from urllib.parse import urlsplit

from agora.search.classify import classify_source, publisher_for
from agora.search.models import ExternalSource, RawSearchResult, SourceKind
from agora.search.sanitize import clean_text
from agora.search.urls import InvalidSourceUrlError, canonical_url, source_id

MAX_TITLE_CHARS = 300
MAX_PUBLISHER_CHARS = 200
MAX_OPINION_SOURCES = 2
"""Opinion pieces kept per search: context, never a substitute for
empirical evidence."""
DUPLICATE_SIMILARITY = 0.8
"""Token Jaccard similarity of title + snippet above which a result
repeats an earlier one."""
_MIN_DUPLICATE_TOKENS = 6
_TIERS: dict[SourceKind, int] = {
  'official_statistics': 0,
  'legislation': 0,
  'primary_source': 0,
  'journalism': 1,
  'unknown': 1,
  'party_publication': 1,
  'opinion': 2,
}
_WORD = re.compile(r'\w+')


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
  merged, see the module doc for the selection) and the number of
  results dropped for an invalid URL. Metadata the provider omitted
  stays empty."""
  sources: list[ExternalSource] = []
  seen: set[str] = set()
  dropped = 0
  for result in raw:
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
        source_kind=classify_source(url, party_domains, title=title),
        provider=provider,
        query_hash=query_hash,
      )
    )
  return select_sources(sources, max_results), dropped


def select_sources(
  sources: Iterable[ExternalSource], max_results: int
) -> list[ExternalSource]:
  """Distinct arguments, capped opinion, best evidence tier first."""
  kept: list[ExternalSource] = []
  tokens: list[frozenset[str]] = []
  opinions = 0
  for source in sources:
    words = _tokens(f'{source.title or ""} {source.excerpt}')
    if any(_repeats(words, other) for other in tokens):
      continue
    if source.source_kind == 'opinion':
      if opinions >= MAX_OPINION_SOURCES:
        continue
      opinions += 1
    kept.append(source)
    tokens.append(words)
  kept.sort(key=lambda s: _TIERS[s.source_kind])
  return kept[:max_results]


def _tokens(text: str) -> frozenset[str]:
  folded = unicodedata.normalize('NFKD', text.casefold())
  plain = ''.join(c for c in folded if not unicodedata.combining(c))
  return frozenset(_WORD.findall(plain))


def _repeats(a: frozenset[str], b: frozenset[str]) -> bool:
  if min(len(a), len(b)) < _MIN_DUPLICATE_TOKENS:
    return False  # too little text to judge
  return len(a & b) / len(a | b) >= DUPLICATE_SIMILARITY
