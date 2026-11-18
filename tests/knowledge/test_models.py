from datetime import date

import pytest
from pydantic import ValidationError

from agora.knowledge.models import (
  CITATION_EXCERPT_MAX_CHARS,
  Chunk,
  Citation,
  Document,
  DocumentFormat,
  DocumentStatus,
  RetrievalResult,
  RetrievedPassage,
  chunk_id_for,
  citation_excerpt,
  clean_title,
  clean_version,
  content_hash,
  document_id_for,
  parse_iso_date,
  source_key_for,
)
from agora.shared.types import utc_now


def test_document_id_is_deterministic_and_case_insensitive() -> None:
  first = document_id_for('Programa.PDF', 'pfn')

  assert first == document_id_for('programa.pdf', 'pfn')
  assert first.startswith('doc-')
  assert len(first) == len('doc-') + 16


def test_document_id_depends_on_party() -> None:
  assert document_id_for('programa.pdf', 'pfn') != document_id_for(
    'programa.pdf', 'ufs'
  )
  assert document_id_for('programa.pdf', None) != document_id_for(
    'programa.pdf', 'pfn'
  )


def test_chunk_id_and_content_hash() -> None:
  assert chunk_id_for('doc-abc', 7) == 'doc-abc:0007'
  assert content_hash(b'abc') == content_hash(b'abc')
  assert content_hash(b'abc') != content_hash(b'abd')
  assert len(content_hash(b'')) == 64


def make_document(**overrides: object) -> Document:
  now = utc_now()
  data: dict[str, object] = {
    'id': document_id_for('programa.pdf', 'pfn'),
    'filename': 'programa.pdf',
    'party_id': 'pfn',
    'source_type': 'party_program',
    'format': DocumentFormat.PDF,
    'content_hash': content_hash(b'x'),
    'status': DocumentStatus.PENDING,
    'ingested_at': now,
    'updated_at': now,
  }
  data.update(overrides)
  return Document.model_validate(data)


def test_document_defaults_and_frozen() -> None:
  document = make_document()

  assert document.chunk_count == 0
  assert document.error_code is None
  assert document.embedding_space is None
  with pytest.raises(ValidationError):
    document.filename = 'otro.pdf'  # type: ignore[misc]


def test_document_rejects_unknown_source_type() -> None:
  with pytest.raises(ValidationError):
    make_document(source_type='web')


def test_citation_has_phase_2_shape() -> None:
  citation = Citation(
    document_id='doc-1',
    chunk_id='doc-1:0000',
    filename='programa.pdf',
    page=None,
    section=None,
    excerpt='x',
  )

  assert citation.page is None
  with pytest.raises(ValidationError):
    Citation(
      document_id='doc-1',
      chunk_id='doc-1:0000',
      filename='programa.pdf',
      excerpt='x' * 1000,
    )


def test_retrieval_result_empty_flag_follows_passages() -> None:
  chunk = Chunk(
    chunk_id='doc-1:0000',
    document_id='doc-1',
    index=0,
    text='Texto',
  )
  passage = RetrievedPassage(
    chunk=chunk,
    score=0.8,
    filename='programa.pdf',
    party_id='pfn',
    source_type='party_program',
  )

  assert RetrievalResult(passages=()).empty is True
  assert RetrievalResult(passages=(passage,)).empty is False
  with pytest.raises(ValidationError):
    RetrievalResult(passages=(passage,), empty=True)


def test_citation_excerpt_keeps_short_text_and_collapses_spaces() -> None:
  assert citation_excerpt('  Vivienda\n pública  ') == 'Vivienda pública'


def test_citation_excerpt_cuts_at_a_word_boundary() -> None:
  text = ' '.join(['palabra'] * 100)

  excerpt = citation_excerpt(text, limit=50)

  assert len(excerpt) <= 50
  assert excerpt.endswith('palabra…')
  assert len(citation_excerpt(text)) <= CITATION_EXCERPT_MAX_CHARS


@pytest.mark.parametrize(
  'value', ['2023-02-29', '2023-13-01', '01/02/2023', '2023-1-1', 20230101]
)
def test_invalid_document_dates_are_rejected(value: object) -> None:
  with pytest.raises(ValueError, match='AAAA-MM-DD'):
    parse_iso_date(value)


def test_metadata_labels_are_cleaned_and_bounded() -> None:
  assert parse_iso_date('  ') is None
  assert parse_iso_date('2024-02-29') == date(2024, 2, 29)
  assert clean_title(' Programa\n<b>2023</b>\t ') == 'Programa <b>2023</b>'
  assert clean_version('   ') is None
  with pytest.raises(ValueError, match='60'):
    clean_version('v' * 61)
  assert source_key_for('  Programa   ELECTORAL ') == 'programa electoral'
