"""Per-debate retrieval cache: one embedding and search per repeated query.

A debate run asks the same retrieval question more than once: parallel
openings share the opening query (each with its own party quota), a
fact-check round searches a claim with and without the target party's
filter, and identical claims recur. `RetrievalCache` keeps two LRUs of
one run:

- query vectors, keyed by the service and the exact query text: the
  local embedding (the expensive step) runs once per text, whichever
  party, filter or limit searches with it; vectors do not depend on the
  corpus, so a document change keeps them;
- reports, the last `max_entries` of them, keyed by

- the service (its identity: one per embedding space),
- the index's `corpus_version` (bumped by every upsert or delete),
- the search kind (`global` or `party`) with its party id,
- the exact query text, the filters and the limit.

The query is not normalized: the embedder sees the exact text, so any
rewrite could change the vector and the passages. A hit therefore
returns exactly the passages the uncached search returned; only
`latency_ms` (the lookup time) and `cache_hit` differ. When the corpus
version changes every entry of that service is dropped, so a new or
removed document is never hidden by the cache. Report hits, misses and
vector hits are counted for diagnostics. The cache holds passages
(already local and bounded), never prompts.
"""

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence

from agora.knowledge.models import RetrievalFilters
from agora.knowledge.retrieval import RetrievalReport, RetrievalService

DEFAULT_MAX_ENTRIES = 256

# The service itself (not its `id`) keeps it alive, so a key can never
# match a later service that reused the same address.
_Key = tuple[
  RetrievalService, int, str, str | None, str, str | None, int | None
]


class RetrievalCache:
  """LRU of `RetrievalReport`s for one debate run (see the module doc)."""

  def __init__(self, max_entries: int = DEFAULT_MAX_ENTRIES) -> None:
    if max_entries < 1:
      raise ValueError('max_entries must be positive')
    self._max = max_entries
    self._entries: OrderedDict[_Key, RetrievalReport] = OrderedDict()
    self._versions: dict[RetrievalService, int] = {}
    self._vectors: OrderedDict[tuple[RetrievalService, str], list[float]] = (
      OrderedDict()
    )
    self.hits = 0
    self.misses = 0
    self.vector_hits = 0
    self.invalidations = 0

  def __len__(self) -> int:
    return len(self._entries)

  async def search(
    self,
    service: RetrievalService,
    query: str,
    *,
    filters: RetrievalFilters | None = None,
    limit: int | None = None,
  ) -> RetrievalReport:
    """`service.search`, served from the cache when possible."""
    key = self._key(service, 'global', None, query, filters, limit)

    async def search(vector: Sequence[float] | None) -> RetrievalReport:
      return await service.search(
        query, filters=filters, limit=limit, vector=vector
      )

    return await self._through(key, service, query, search)

  async def search_for_party(
    self, service: RetrievalService, query: str, party_id: str
  ) -> RetrievalReport:
    """`service.search_for_party`, served from the cache when possible."""
    key = self._key(service, 'party', party_id, query, None, None)

    async def search(vector: Sequence[float] | None) -> RetrievalReport:
      return await service.search_for_party(query, party_id, vector=vector)

    return await self._through(key, service, query, search)

  def _key(
    self,
    service: RetrievalService,
    kind: str,
    party_id: str | None,
    query: str,
    filters: RetrievalFilters | None,
    limit: int | None,
  ) -> _Key:
    version = service.corpus_version
    if self._versions.get(service, version) != version:
      self._invalidate(service)
    self._versions[service] = version
    filters_key = None if filters is None else filters.model_dump_json()
    return (service, version, kind, party_id, query, filters_key, limit)

  def _invalidate(self, service: RetrievalService) -> None:
    stale = [k for k in self._entries if k[0] is service]
    for key in stale:
      del self._entries[key]
    self.invalidations += 1

  async def _vector(
    self, service: RetrievalService, query: str
  ) -> list[float] | None:
    """The query's vector, embedded once; `None` for a blank query
    (the service answers it without embedding)."""
    if not query.strip():
      return None
    key = (service, query)
    vector = self._vectors.get(key)
    if vector is not None:
      self._vectors.move_to_end(key)
      self.vector_hits += 1
      return vector
    vector = await asyncio.to_thread(service.embed_query, query)
    self._vectors[key] = vector
    while len(self._vectors) > self._max:
      self._vectors.popitem(last=False)
    return vector

  async def _through(
    self,
    key: _Key,
    service: RetrievalService,
    query: str,
    search: Callable[[Sequence[float] | None], Awaitable[RetrievalReport]],
  ) -> RetrievalReport:
    started = time.perf_counter()
    cached = self._entries.get(key)
    if cached is not None:
      self._entries.move_to_end(key)
      self.hits += 1
      return cached.model_copy(
        update={
          'cache_hit': True,
          'latency_ms': (time.perf_counter() - started) * 1000,
        }
      )
    self.misses += 1
    report = await search(await self._vector(service, query))
    self._entries[key] = report
    self._entries.move_to_end(key)
    while len(self._entries) > self._max:
      self._entries.popitem(last=False)
    return report
