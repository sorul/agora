"""Semantic retrieval over the local corpus, independent of the LLM."""

import asyncio
import math
import time
from collections.abc import Iterable, Sequence

from pydantic import BaseModel, ConfigDict

from agora.knowledge.models import (
  RetrievalFilters,
  RetrievalResult,
  RetrievedPassage,
)
from agora.knowledge.ports import Embedder, VectorIndex


class RetrievalReport(BaseModel):
  """A result plus diagnostics; holds no query text.

  `top_score` is the best raw candidate score, even when it fell below
  `min_score`, so "insufficient evidence" can be told from "no corpus".
  """

  model_config = ConfigDict(frozen=True)

  result: RetrievalResult
  latency_ms: float
  top_score: float | None = None
  candidate_count: int = 0


class RetrievalService:
  """query -> filters -> top_k -> min score -> dedupe -> char budget.

  `search_for_party` reserves `ceil(top_k * own_party_share)` of the
  `top_k` slots for one party's documents (a filtered search), ahead of
  the global ranking: without it the top passages can all come from
  another party's programme. A share of 0 is the plain global search.
  The own passages also keep to the same share of `max_context_chars`
  (the best one is always admitted when it fits the whole budget), so a
  few long own passages cannot crowd the global ones out; the room they
  leave goes to the global ranking.
  """

  def __init__(
    self,
    embedder: Embedder,
    index: VectorIndex,
    *,
    top_k: int,
    min_score: float,
    max_context_chars: int,
    own_party_share: float = 0.0,
  ) -> None:
    if index.space_id != embedder.space_id:
      raise ValueError('the index and the embedder use different spaces')
    if top_k < 1 or max_context_chars < 1:
      raise ValueError('top_k and max_context_chars must be positive')
    if not 0 <= own_party_share <= 1:
      raise ValueError('own_party_share must be between 0 and 1')
    self._embedder = embedder
    self._index = index
    self._top_k = top_k
    self._min_score = min_score
    self._max_context_chars = max_context_chars
    self._own_limit = _share_of(top_k, own_party_share)
    self._own_chars = _share_of(max_context_chars, own_party_share)

  def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
    """Embed texts as passages with this service's local embedder
    (blocking; used by the repetition check of debate runs)."""
    return self._embedder.embed_passages(texts)

  async def retrieve(
    self,
    query: str,
    *,
    filters: RetrievalFilters | None = None,
    limit: int | None = None,
  ) -> RetrievalResult:
    report = await self.search(query, filters=filters, limit=limit)
    return report.result

  async def search(
    self,
    query: str,
    *,
    filters: RetrievalFilters | None = None,
    limit: int | None = None,
  ) -> RetrievalReport:
    """Like `retrieve`, with latency and score diagnostics."""
    if not query.strip():
      return RetrievalReport(result=RetrievalResult(), latency_ms=0.0)
    started = time.perf_counter()
    candidates = await asyncio.to_thread(
      self._search_sync, query, filters, limit or self._top_k
    )
    passages = self._select(_by_score(candidates))
    return RetrievalReport(
      result=RetrievalResult(passages=passages),
      latency_ms=(time.perf_counter() - started) * 1000,
      top_score=max((c.score for c in candidates), default=None),
      candidate_count=len(candidates),
    )

  async def search_for_party(
    self, query: str, party_id: str
  ) -> RetrievalReport:
    """Up to the own-party share from `party_id`'s documents first, then
    the global ranking; deduplicated, at most `top_k`, within the char
    budget. A party without documents simply gets the global result."""
    if self._own_limit == 0:
      return await self.search(query)
    if not query.strip():
      return RetrievalReport(result=RetrievalResult(), latency_ms=0.0)
    started = time.perf_counter()
    # One embedding, both searches in the same worker thread.
    own, overall = await asyncio.to_thread(
      self._search_party_sync, query, party_id
    )
    passages = self._select(
      self._own_part(own), _by_score(overall), cap=self._top_k
    )
    unique = {c.chunk.chunk_id: c.score for c in (*own, *overall)}
    return RetrievalReport(
      result=RetrievalResult(passages=passages),
      latency_ms=(time.perf_counter() - started) * 1000,
      top_score=max(unique.values(), default=None),
      candidate_count=len(unique),
    )

  def _own_part(
    self, own: Iterable[RetrievedPassage]
  ) -> list[RetrievedPassage]:
    """The best own passages within the own slots and the own share of
    the char budget; the first one only needs to fit the whole budget."""
    chosen: list[RetrievedPassage] = []
    used = 0
    for passage in _by_score(own)[: self._own_limit]:
      size = len(passage.chunk.text)
      if passage.score < self._min_score or size > self._max_context_chars:
        continue
      if chosen and used + size > self._own_chars:
        continue
      chosen.append(passage)
      used += size
    return chosen

  def _search_party_sync(
    self, query: str, party_id: str
  ) -> tuple[list[RetrievedPassage], list[RetrievedPassage]]:
    vector = self._embedder.embed_query(query)
    own = self._index.search(
      vector,
      limit=self._own_limit,
      filters=RetrievalFilters(party_ids=(party_id,)),
    )
    overall = self._index.search(vector, limit=self._top_k)
    return own, overall

  def _search_sync(
    self, query: str, filters: RetrievalFilters | None, limit: int
  ) -> list[RetrievedPassage]:
    vector = self._embedder.embed_query(query)
    return self._index.search(vector, limit=limit, filters=filters)

  def _select(
    self,
    *groups: Iterable[RetrievedPassage],
    cap: int | None = None,
  ) -> tuple[RetrievedPassage, ...]:
    """Groups in order, each already ranked; at most `cap` passages."""
    selected: list[RetrievedPassage] = []
    seen: set[str] = set()
    used = 0
    for passage in (p for group in groups for p in group):
      if len(selected) == cap:
        break
      if passage.score < self._min_score or passage.chunk.chunk_id in seen:
        continue
      size = len(passage.chunk.text)
      if used + size > self._max_context_chars:
        # Skip rather than truncate; a shorter later passage may still fit.
        continue
      seen.add(passage.chunk.chunk_id)
      used += size
      selected.append(passage)
    return tuple(selected)


def _share_of(total: int, share: float) -> int:
  """`ceil(total * share)`, rounded first so float error never adds one
  (`25 * 0.28` is `7.000000000000001`)."""
  return math.ceil(round(total * share, 9))


def _by_score(
  passages: Iterable[RetrievedPassage],
) -> list[RetrievedPassage]:
  return sorted(passages, key=lambda p: p.score, reverse=True)
