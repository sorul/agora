"""Semantic retrieval over the local corpus, independent of the LLM."""

import asyncio
import time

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
  """query -> filters -> top_k -> min score -> dedupe -> char budget."""

  def __init__(
    self,
    embedder: Embedder,
    index: VectorIndex,
    *,
    top_k: int,
    min_score: float,
    max_context_chars: int,
  ) -> None:
    if index.space_id != embedder.space_id:
      raise ValueError('the index and the embedder use different spaces')
    if top_k < 1 or max_context_chars < 1:
      raise ValueError('top_k and max_context_chars must be positive')
    self._embedder = embedder
    self._index = index
    self._top_k = top_k
    self._min_score = min_score
    self._max_context_chars = max_context_chars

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
    passages = self._select(candidates)
    return RetrievalReport(
      result=RetrievalResult(passages=passages),
      latency_ms=(time.perf_counter() - started) * 1000,
      top_score=max((c.score for c in candidates), default=None),
      candidate_count=len(candidates),
    )

  def _search_sync(
    self, query: str, filters: RetrievalFilters | None, limit: int
  ) -> list[RetrievedPassage]:
    vector = self._embedder.embed_query(query)
    return self._index.search(vector, limit=limit, filters=filters)

  def _select(
    self, candidates: list[RetrievedPassage]
  ) -> tuple[RetrievedPassage, ...]:
    selected: list[RetrievedPassage] = []
    seen: set[str] = set()
    used = 0
    for passage in sorted(candidates, key=lambda p: p.score, reverse=True):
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
