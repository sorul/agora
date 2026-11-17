from pathlib import Path

import pytest

from agora.knowledge.embeddings import HashingEmbedder
from agora.knowledge.models import RetrievalFilters, SourceType
from agora.knowledge.qdrant_index import QdrantVectorIndex
from agora.knowledge.retrieval import RetrievalService
from tests.knowledge.conftest import Stack, open_stack

PFN_PROGRAM = (
  'Vivienda. Construiremos cien mil viviendas públicas en alquiler.\n\n'
  'Fiscalidad. Bajaremos el impuesto de sociedades al quince por ciento.'
)
UFS_PROGRAM = (
  'Fiscalidad. Subiremos el impuesto de sociedades al treinta por ciento.\n'
  '\nTransporte. Tren de cercanías gratuito para estudiantes.'
)
REPORT = 'Informe neutral: el parque de vivienda pública es del dos por ciento.'


async def _seed(stack: Stack) -> dict[str, str]:
  ids = {}
  for name, data, party, source in (
    ('pfn.txt', PFN_PROGRAM, 'pfn', 'party_program'),
    ('ufs.md', UFS_PROGRAM, 'ufs', 'party_program'),
    ('informe.txt', REPORT, None, 'reference'),
  ):
    source_type: SourceType = source  # type: ignore[assignment]
    outcome = await stack.ingestion.ingest(
      data.encode(), name, party_id=party, source_type=source_type
    )
    ids[name] = outcome.document.id
  return ids


async def test_relevant_passage_ranks_first(stack: Stack) -> None:
  await _seed(stack)

  result = await stack.retrieval.retrieve('transporte tren cercanías')

  assert not result.empty
  assert 'Tren de cercanías' in result.passages[0].chunk.text
  assert result.passages[0].party_id == 'ufs'
  scores = [p.score for p in result.passages]
  assert scores == sorted(scores, reverse=True)


async def test_cross_party_search_returns_contradictory_positions(
  stack: Stack,
) -> None:
  await _seed(stack)

  result = await stack.retrieval.retrieve('impuesto de sociedades')

  by_party = {p.party_id: p.chunk.text for p in result.passages[:2]}
  assert set(by_party) == {'pfn', 'ufs'}
  assert 'quince' in by_party['pfn']
  assert 'treinta' in by_party['ufs']


async def test_filters_by_party_document_and_source(stack: Stack) -> None:
  ids = await _seed(stack)

  by_party = await stack.retrieval.retrieve(
    'vivienda impuesto', filters=RetrievalFilters(party_ids=('ufs',))
  )
  by_document = await stack.retrieval.retrieve(
    'vivienda', filters=RetrievalFilters(document_ids=(ids['informe.txt'],))
  )
  by_source = await stack.retrieval.retrieve(
    'vivienda', filters=RetrievalFilters(source_types=('reference',))
  )

  assert {p.party_id for p in by_party.passages} == {'ufs'}
  assert {p.chunk.document_id for p in by_document.passages} == {
    ids['informe.txt']
  }
  assert [p.source_type for p in by_source.passages] == ['reference']


async def test_blank_or_unmatched_query_is_explicitly_empty(
  stack: Stack,
) -> None:
  await _seed(stack)

  blank = await stack.retrieval.search('   ')
  assert blank.result.empty and blank.result.passages == ()
  assert stack.embedder.queries == 0

  unmatched = await stack.retrieval.retrieve('astronomía exoplanetas')
  assert unmatched.empty


async def test_empty_corpus_returns_empty_result(stack: Stack) -> None:
  report = await stack.retrieval.search('vivienda')

  assert report.result.empty
  assert report.top_score is None
  assert report.candidate_count == 0


async def test_insufficient_information_falls_below_min_score(
  tmp_path: Path,
) -> None:
  strict = await open_stack(tmp_path, min_score=0.6)
  try:
    await _seed(strict)

    report = await strict.retrieval.search(
      'qué opinan de la vivienda y la sanidad y la educación y la energía'
    )

    assert report.result.empty
    assert report.top_score is not None
    assert 0 < report.top_score < 0.6
    assert report.latency_ms >= 0
  finally:
    await strict.close()


async def test_context_budget_limits_passages(stack: Stack) -> None:
  for party in ('a', 'b', 'c', 'd'):
    await stack.ingestion.ingest(
      (f'Vivienda pública del partido {party}. ' * 15).encode(),
      f'{party}.txt',
      party_id=party,
      source_type='party_program',
    )
  tight = RetrievalService(
    stack.embedder,
    stack.index,
    top_k=6,
    min_score=0.05,
    max_context_chars=1000,
  )

  everything = await stack.retrieval.retrieve('vivienda')
  limited = await tight.retrieve('vivienda')

  assert len(everything.passages) == 4
  assert 0 < len(limited.passages) < 4
  assert sum(len(p.chunk.text) for p in limited.passages) <= 1000


async def test_limit_overrides_top_k(stack: Stack) -> None:
  await _seed(stack)

  result = await stack.retrieval.retrieve('vivienda impuesto', limit=1)

  assert len(result.passages) == 1


def test_service_refuses_mismatched_spaces(stack: Stack) -> None:
  with pytest.raises(ValueError, match='spaces'):
    RetrievalService(
      HashingEmbedder(32),
      stack.index,
      top_k=6,
      min_score=0.3,
      max_context_chars=4000,
    )


def test_index_type_is_local(stack: Stack) -> None:
  assert isinstance(stack.index, QdrantVectorIndex)
