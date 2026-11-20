"""`rag.retrieval` logs and `retrieval` traces of documentary grounding,
over the real local stack (hashing embedder, Qdrant local mode)."""

import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from agora.knowledge.cache import RetrievalCache
from agora.knowledge.errors import KnowledgeUnavailableError
from agora.knowledge.retrieval import RetrievalService
from agora.observability import TraceEvent, TraceRecorder
from agora.orchestration.grounding import retrieve_evidence
from tests.knowledge.stack import Stack, open_stack

HOUSING = 'Construiremos vivienda pública en alquiler asequible para jóvenes.'
QUERY = 'vivienda en alquiler para jóvenes'


class MemoryStore:
  def __init__(self) -> None:
    self.events: list[TraceEvent] = []

  async def append(self, event: TraceEvent) -> None:
    self.events.append(event)

  async def close(self) -> None:
    pass


@pytest.fixture
async def stack(tmp_path: Path) -> AsyncIterator[Stack]:
  opened = await open_stack(tmp_path)
  await opened.ingestion.ingest(
    HOUSING.encode(), 'a.txt', party_id='psoe', source_type='party_program'
  )
  try:
    yield opened
  finally:
    await opened.close()


def rag_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
  return [
    r for r in caplog.records if getattr(r, 'event', '') == 'rag.retrieval'
  ]


async def retrieve(
  provider: Any,
  *,
  query: str = QUERY,
  cache: RetrievalCache | None = None,
  trace: TraceRecorder | None = None,
  party_id: str | None = 'psoe',
) -> int:
  evidence = await retrieve_evidence(
    provider,
    query,
    debate_id='d1',
    round_number=2,
    agent_id='psoe',
    logs=None,
    party_id=party_id,
    cache=cache,
    trace=trace,
  )
  return len(evidence)


async def test_a_search_is_logged_and_traced_without_text(
  stack: Stack, caplog: pytest.LogCaptureFixture
) -> None:
  caplog.set_level(logging.INFO)
  store = MemoryStore()

  async def open_store() -> MemoryStore:
    return store

  async def provider() -> RetrievalService:
    return stack.retrieval

  cache = RetrievalCache()
  trace = TraceRecorder(open_store)
  assert await retrieve(provider, cache=cache, trace=trace) == 1
  assert await retrieve(provider, cache=cache, trace=trace) == 1

  first, second = rag_records(caplog)
  fields: dict[str, Any] = first.__dict__
  assert fields['debate_id'] == 'd1'
  assert fields['passages'] == 1
  assert fields['party_filter'] == 'psoe'
  assert fields['empty_reason'] is None
  assert fields['cache_hit'] is False
  assert second.__dict__['cache_hit'] is True
  assert fields['top_score'] == fields['min_score']
  assert isinstance(fields['duration_ms'], float)
  document = (await stack.repo.list_documents())[0]
  assert fields['document_ids'] == [document.id]
  assert [e.kind for e in store.events] == ['retrieval', 'retrieval']
  assert store.events[0].round_number == 2
  assert store.events[1].payload['cache_hit'] is True
  dumped = json.dumps([e.payload for e in store.events], ensure_ascii=False)
  dumped += first.getMessage() + json.dumps(fields, default=str)
  assert 'alquiler' not in dumped and QUERY not in dumped


async def test_an_unavailable_index_is_reported_as_no_index(
  caplog: pytest.LogCaptureFixture,
) -> None:
  caplog.set_level(logging.INFO)

  async def unavailable() -> RetrievalService:
    raise KnowledgeUnavailableError('model missing')

  assert await retrieve(unavailable) == 0
  assert await retrieve(None) == 0

  failed, missing = rag_records(caplog)
  assert failed.__dict__['empty_reason'] == 'no_index'
  assert failed.__dict__['error'] == 'KnowledgeUnavailableError'
  assert missing.__dict__['empty_reason'] == 'no_index'
  assert missing.__dict__['error'] == 'not_configured'


async def test_empty_results_log_their_reason(
  tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
  caplog.set_level(logging.INFO)
  strict = await open_stack(tmp_path, min_score=0.99)
  try:

    async def provider() -> RetrievalService:
      return strict.retrieval

    assert await retrieve(provider, party_id=None) == 0
    await strict.ingestion.ingest(
      HOUSING.encode(), 'a.txt', party_id='psoe', source_type='party_program'
    )
    assert await retrieve(provider, party_id=None) == 0
  finally:
    await strict.close()

  empty, low = rag_records(caplog)
  assert empty.__dict__['empty_reason'] == 'no_documents'
  assert low.__dict__['empty_reason'] == 'below_min_score'
  assert low.__dict__['top_score'] is not None
  assert low.__dict__['min_score'] is None
