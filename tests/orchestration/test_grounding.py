"""Citation parsing/validation and evidence retrieval for documentary
debates."""

from typing import Any

import pytest

from agora.debate.models import EvidenceStatus, Intervention, InterventionKind
from agora.knowledge.errors import KnowledgeUnavailableError
from agora.knowledge.models import (
  CITATION_EXCERPT_MAX_CHARS,
  Chunk,
  RetrievalLogEntry,
  RetrievedPassage,
)
from agora.knowledge.retrieval import RetrievalService
from agora.orchestration.grounding import (
  MAX_QUERY_CHARS,
  build_retrieval_query,
  number_passages,
  retrieve_evidence,
  validate_citations,
)


def passage(n: int, text: str = 'Texto del fragmento.') -> RetrievedPassage:
  return RetrievedPassage(
    chunk=Chunk(
      chunk_id=f'doc-{n}:0000',
      document_id=f'doc-{n}',
      index=0,
      text=text,
      page=n,
      section=None,
    ),
    score=1.0 - n / 10,
    filename=f'doc{n}.txt',
    party_id=None,
    source_type='reference',
  )


EVIDENCE = number_passages([passage(1), passage(2), passage(3)])


def test_markers_follow_rank_order() -> None:
  assert [e.marker for e in EVIDENCE] == ['F1', 'F2', 'F3']
  assert EVIDENCE[0].label == '[F1]'


def test_valid_marker_becomes_a_citation_of_that_passage() -> None:
  outcome = validate_citations('Según [F2], hay datos.', EVIDENCE)

  assert outcome.evidence_status is EvidenceStatus.SUPPORTED
  assert outcome.invalid_markers == ()
  [citation] = outcome.citations
  assert citation.chunk_id == 'doc-2:0000'
  assert citation.document_id == 'doc-2'
  assert citation.filename == 'doc2.txt'
  assert citation.page == 2
  assert citation.excerpt == 'Texto del fragmento.'


def test_duplicates_are_dropped_keeping_first_appearance_order() -> None:
  outcome = validate_citations('[F3] y [F1]; otra vez [F3] y [F1].', EVIDENCE)

  assert [c.chunk_id for c in outcome.citations] == [
    'doc-3:0000',
    'doc-1:0000',
  ]


@pytest.mark.parametrize(
  'text', ['Datos [F1, F3].', 'Datos [F1][F3].', 'Datos [F1; F3].']
)
def test_grouped_and_chained_markers(text: str) -> None:
  outcome = validate_citations(text, EVIDENCE)

  assert [c.chunk_id for c in outcome.citations] == [
    'doc-1:0000',
    'doc-3:0000',
  ]


def test_fabricated_marker_is_recorded_and_not_cited() -> None:
  outcome = validate_citations('Según [F9] y [F1, F7], y [F9].', EVIDENCE)

  assert [c.chunk_id for c in outcome.citations] == ['doc-1:0000']
  assert outcome.invalid_markers == ('[F9]', '[F7]')
  assert outcome.evidence_status is EvidenceStatus.SUPPORTED


def test_only_invalid_markers_is_unsupported() -> None:
  outcome = validate_citations('Según [F9], todo cambia.', EVIDENCE)

  assert outcome.citations == ()
  assert outcome.evidence_status is EvidenceStatus.UNSUPPORTED


def test_text_without_markers_is_unsupported() -> None:
  outcome = validate_citations('Opino que sí [sin verificar].', EVIDENCE)

  assert outcome.evidence_status is EvidenceStatus.UNSUPPORTED
  assert outcome.invalid_markers == ()


def test_nothing_retrieved_is_no_evidence_and_any_marker_is_invalid() -> None:
  outcome = validate_citations('Según [F1], sí.', ())

  assert outcome.evidence_status is EvidenceStatus.NO_EVIDENCE
  assert outcome.citations == ()
  assert outcome.invalid_markers == ('[F1]',)


def test_marker_like_text_quoted_from_a_document_is_not_a_citation() -> None:
  # A document said "(F7)" (neutralized from "[F7]"); only real
  # bracketed markers count, and F7 is not one of this turn's passages.
  evidence = number_passages([passage(1, 'Ver anexo [F7] para más datos.')])

  outcome = validate_citations('Como dice (F7) y [F7], ver [F1].', evidence)

  assert [c.chunk_id for c in outcome.citations] == ['doc-1:0000']
  assert outcome.invalid_markers == ('[F7]',)


def test_long_passages_give_short_word_boundary_excerpts() -> None:
  evidence = number_passages([passage(1, 'palabra ' * 200)])

  [citation] = validate_citations('[F1]', evidence).citations

  assert len(citation.excerpt) <= CITATION_EXCERPT_MAX_CHARS
  assert citation.excerpt.endswith('palabra…')


def intervention(content: str) -> Intervention:
  return Intervention(
    id='i1',
    debate_id='d1',
    round_number=1,
    sequence=1,
    speaker_id='p1',
    kind=InterventionKind.OPENING,
    content=content,
  )


def test_query_combines_question_and_latest_intervention_bounded() -> None:
  assert build_retrieval_query('¿Vivienda?', ()) == '¿Vivienda?'
  query = build_retrieval_query(
    '¿Vivienda?', [intervention('antigua'), intervention('reciente')]
  )
  assert query == '¿Vivienda?\nreciente'
  long = build_retrieval_query('¿Vivienda?', [intervention('x' * 5000)])
  assert len(long) == MAX_QUERY_CHARS


class FakeLogs:
  def __init__(self) -> None:
    self.entries: list[RetrievalLogEntry] = []

  async def append(self, entry: RetrievalLogEntry) -> None:
    self.entries.append(entry)

  async def list_for_debate(self, debate_id: str) -> list[RetrievalLogEntry]:
    return self.entries


async def run_retrieval(provider: Any, logs: FakeLogs) -> Any:
  return await retrieve_evidence(
    provider,
    '¿Vivienda?',
    debate_id='d1',
    round_number=1,
    agent_id='p1',
    logs=logs,
  )


async def test_unavailable_knowledge_means_no_evidence() -> None:
  async def unavailable() -> RetrievalService:
    raise KnowledgeUnavailableError('model missing')

  logs = FakeLogs()

  assert await run_retrieval(unavailable, logs) == ()
  assert logs.entries == []


async def test_search_errors_mean_no_evidence() -> None:
  class Broken:
    async def search(self, query: str) -> Any:
      raise RuntimeError('qdrant exploded')

  async def provider() -> Any:
    return Broken()

  assert await run_retrieval(provider, FakeLogs()) == ()


async def test_missing_provider_means_no_evidence() -> None:
  assert await run_retrieval(None, FakeLogs()) == ()


async def test_speaker_turn_reserves_passages_for_its_own_party() -> None:
  # Imported here to keep the quota fixtures in one place.
  from tests.knowledge.test_party_quota import PP, PSOE, FakeIndex, service

  quota = service(FakeIndex(*PSOE, *PP))

  async def provider() -> RetrievalService:
    return quota

  logs = FakeLogs()
  evidence = await retrieve_evidence(
    provider,
    '¿Vivienda?',
    debate_id='d1',
    round_number=2,
    agent_id='pp',
    logs=logs,
    party_id='pp',
  )

  assert [(e.marker, e.passage.chunk.chunk_id) for e in evidence] == [
    ('F1', 'pp:0'),
    ('F2', 'pp:1'),
    ('F3', 'psoe:0'),
    ('F4', 'psoe:1'),
    ('F5', 'psoe:2'),
    ('F6', 'psoe:3'),
  ]
  # One diagnostics row for the whole turn, over the merged result.
  [entry] = logs.entries
  assert entry.agent_id == 'pp'
  assert entry.round_number == 2
  assert entry.result_count == 6
  assert entry.chunk_ids == tuple(e.passage.chunk.chunk_id for e in evidence)
  assert entry.top_score == pytest.approx(0.90)


async def test_without_a_party_the_turn_uses_the_global_search() -> None:
  from tests.knowledge.test_party_quota import PP, PSOE, FakeIndex, service

  quota = service(FakeIndex(*PSOE, *PP))

  async def provider() -> RetrievalService:
    return quota

  evidence = await run_retrieval(provider, FakeLogs())

  assert [e.passage.chunk.chunk_id for e in evidence] == [
    p.chunk.chunk_id for p in PSOE
  ]
