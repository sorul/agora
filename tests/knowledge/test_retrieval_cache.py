"""The per-debate retrieval cache and retrieval empty-result reasons, over
the real local stack (hashing embedder, Qdrant local mode, SQLite)."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from agora.knowledge.cache import RetrievalCache
from agora.knowledge.models import RetrievalFilters
from agora.knowledge.retrieval import (
  EMPTY_BELOW_MIN_SCORE,
  EMPTY_NO_DOCUMENTS,
)
from tests.knowledge.stack import Stack, open_stack

HOUSING = 'Construiremos vivienda pública en alquiler asequible para jóvenes.'
TAXES = 'Bajaremos los impuestos a la compra de vivienda y a las hipotecas.'
QUERY = 'vivienda en alquiler para jóvenes'


@pytest.fixture
async def stack(tmp_path: Path) -> AsyncIterator[Stack]:
  opened = await open_stack(tmp_path)
  try:
    yield opened
  finally:
    await opened.close()


async def ingest(stack: Stack, name: str, text: str, party: str) -> None:
  await stack.ingestion.ingest(
    text.encode(), name, party_id=party, source_type='party_program'
  )


def ids(report_passages: object) -> list[str]:
  assert isinstance(report_passages, tuple)
  return [p.chunk.chunk_id for p in report_passages]


async def test_a_hit_returns_the_same_passages_without_searching(
  stack: Stack,
) -> None:
  await ingest(stack, 'a.txt', HOUSING, 'psoe')
  await ingest(stack, 'b.txt', TAXES, 'pp')
  cache = RetrievalCache()
  uncached = await stack.retrieval.search(QUERY)
  queries = stack.embedder.queries

  first = await cache.search(stack.retrieval, QUERY)
  second = await cache.search(stack.retrieval, QUERY)

  assert first.result == uncached.result == second.result
  assert ids(second.result.passages)
  assert (first.cache_hit, second.cache_hit) == (False, True)
  assert stack.embedder.queries == queries + 1
  assert (cache.hits, cache.misses) == (1, 1)


async def test_party_searches_filters_and_limits_are_separate_keys(
  stack: Stack,
) -> None:
  await ingest(stack, 'a.txt', HOUSING, 'psoe')
  await ingest(stack, 'b.txt', TAXES, 'pp')
  cache = RetrievalCache()

  party = await cache.search_for_party(stack.retrieval, QUERY, 'pp')
  plain = await cache.search(stack.retrieval, QUERY)
  filtered = await cache.search(
    stack.retrieval, QUERY, filters=RetrievalFilters(party_ids=('pp',))
  )
  limited = await cache.search(stack.retrieval, QUERY, limit=1)
  again = await cache.search_for_party(stack.retrieval, QUERY, 'pp')

  assert (cache.hits, cache.misses) == (1, 4)
  expected = await stack.retrieval.search_for_party(QUERY, 'pp')
  assert party.result == again.result == expected.result
  assert all(p.party_id == 'pp' for p in filtered.result.passages)
  assert len(limited.result.passages) <= 1
  assert plain.result == (await stack.retrieval.search(QUERY)).result


async def test_a_document_change_invalidates_the_cache(stack: Stack) -> None:
  await ingest(stack, 'b.txt', TAXES, 'pp')
  cache = RetrievalCache()
  before = await cache.search(stack.retrieval, QUERY)
  version = stack.retrieval.corpus_version

  await ingest(stack, 'a.txt', HOUSING, 'psoe')
  after = await cache.search(stack.retrieval, QUERY)

  assert stack.retrieval.corpus_version > version
  assert not after.cache_hit
  assert cache.invalidations == 1
  assert after.result == (await stack.retrieval.search(QUERY)).result
  assert len(after.result.passages) > len(before.result.passages)

  document = (await stack.repo.list_documents())[0]
  await stack.ingestion.remove(document.id)
  removed = await cache.search(stack.retrieval, QUERY)
  assert not removed.cache_hit
  assert removed.result == (await stack.retrieval.search(QUERY)).result


async def test_the_least_recently_used_entry_is_evicted(stack: Stack) -> None:
  await ingest(stack, 'a.txt', HOUSING, 'psoe')
  cache = RetrievalCache(max_entries=2)

  await cache.search(stack.retrieval, 'vivienda')
  await cache.search(stack.retrieval, 'alquiler')
  await cache.search(stack.retrieval, 'vivienda')  # refreshes it
  await cache.search(stack.retrieval, 'jóvenes')  # evicts 'alquiler'
  await cache.search(stack.retrieval, 'vivienda')
  await cache.search(stack.retrieval, 'alquiler')

  assert len(cache) == 2
  assert (cache.hits, cache.misses) == (2, 4)


async def test_empty_results_say_why(tmp_path: Path) -> None:
  strict = await open_stack(tmp_path, min_score=0.99)
  try:
    empty = await strict.retrieval.search(QUERY)
    assert empty.empty_reason == EMPTY_NO_DOCUMENTS
    await ingest(strict, 'a.txt', HOUSING, 'psoe')
    low = await strict.retrieval.search(QUERY)
    assert low.result.passages == ()
    assert low.empty_reason == EMPTY_BELOW_MIN_SCORE
  finally:
    await strict.close()


def test_the_cache_needs_room() -> None:
  with pytest.raises(ValueError):
    RetrievalCache(max_entries=0)


async def test_each_query_text_is_embedded_once(stack: Stack) -> None:
  await ingest(stack, 'a.txt', HOUSING, 'psoe')
  await ingest(stack, 'b.txt', TAXES, 'pp')
  service = stack.retrieval
  expected = [
    (await service.search_for_party(QUERY, 'psoe')).result,
    (await service.search_for_party(QUERY, 'pp')).result,
    (await service.search(QUERY, limit=1)).result,
  ]
  cache = RetrievalCache()
  queries = stack.embedder.queries

  found = [
    (await cache.search_for_party(service, QUERY, 'psoe')).result,
    (await cache.search_for_party(service, QUERY, 'pp')).result,
    (await cache.search(service, QUERY, limit=1)).result,
  ]
  await ingest(stack, 'c.txt', HOUSING + ' Más.', 'vox')
  after = await cache.search(service, QUERY)
  blank = await cache.search(service, '   ')

  # Four report misses (plus the blank one), one embedding: vectors
  # outlive corpus changes, and a blank query is never embedded.
  assert stack.embedder.queries == queries + 1
  assert (cache.misses, cache.vector_hits) == (5, 3)
  assert found == expected
  assert after.result == (await service.search(QUERY)).result
  assert blank.result.passages == ()
