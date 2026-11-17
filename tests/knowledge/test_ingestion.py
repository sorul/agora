import os
import stat
from pathlib import Path

import pytest

from agora.knowledge.errors import (
  DocumentNotFoundError,
  DocumentTooLargeError,
  DuplicateDocumentError,
  UnsupportedFormatError,
)
from agora.knowledge.ingestion import ERROR_MESSAGES, IngestionOutcome
from agora.knowledge.models import (
  DocumentFormat,
  DocumentStatus,
  IngestionErrorCode,
  content_hash,
  document_id_for,
)
from tests.knowledge.conftest import Stack, open_stack
from tests.knowledge.fixtures import (
  CORRUPTED_DOCX,
  CORRUPTED_PDF,
  SAMPLE_MARKDOWN,
  docx_bytes,
  pdf_bytes,
  write_fixture,
)

HOUSING = (
  'Programa del partido.\n\nConstruiremos vivienda pública en alquiler '
  'asequible para jóvenes.\n\nReduciremos la jornada laboral.'
)


async def _ingest(
  stack: Stack, data: bytes, filename: str, party: str | None = 'pfn'
) -> IngestionOutcome:
  return await stack.ingestion.ingest(
    data, filename, party_id=party, source_type='party_program'
  )


@pytest.mark.parametrize(
  ('filename', 'data', 'expected_format'),
  [
    ('programa.txt', HOUSING.encode(), DocumentFormat.TXT),
    ('programa.md', SAMPLE_MARKDOWN.encode(), DocumentFormat.MARKDOWN),
    (
      'programa.pdf',
      pdf_bytes(['Vivienda pública.', 'Empleo digno.']),
      DocumentFormat.PDF,
    ),
    (
      'programa.docx',
      docx_bytes([('h1', 'Vivienda'), ('p', 'Alquiler asequible.')]),
      DocumentFormat.DOCX,
    ),
  ],
)
async def test_ingests_supported_formats(
  stack: Stack, filename: str, data: bytes, expected_format: DocumentFormat
) -> None:
  outcome = await _ingest(stack, data, filename)

  document = outcome.document
  assert outcome.action == 'created'
  assert document.id == document_id_for(filename, 'pfn')
  assert document.status is DocumentStatus.INDEXED
  assert document.format is expected_format
  assert document.embedding_space == stack.embedder.space_id
  assert document.chunk_count > 0
  assert document.chunk_count == stack.index.count(document.id)
  assert await stack.repo.get(document.id) == document


async def test_pdf_keeps_page_count(stack: Stack) -> None:
  outcome = await _ingest(stack, pdf_bytes(['uno', 'dos', 'tres']), 'p.pdf')

  assert outcome.document.page_count == 3


async def test_managed_copy_is_read_only(stack: Stack, tmp_path: Path) -> None:
  data = HOUSING.encode()
  outcome = await _ingest(stack, data, 'programa.txt')

  copy = (
    tmp_path / 'documents' / outcome.document.id / f'{content_hash(data)}.txt'
  )
  assert copy.read_bytes() == data
  assert stat.S_IMODE(copy.stat().st_mode) == 0o444


async def test_same_file_twice_is_unchanged_without_embedding(
  stack: Stack,
) -> None:
  await _ingest(stack, HOUSING.encode(), 'programa.txt')
  embedded = stack.embedder.passages

  outcome = await _ingest(stack, HOUSING.encode(), 'programa.txt')

  assert outcome.action == 'unchanged'
  assert stack.embedder.passages == embedded


async def test_same_content_under_another_name_is_a_duplicate(
  stack: Stack,
) -> None:
  first = await _ingest(stack, HOUSING.encode(), 'programa.txt')

  with pytest.raises(DuplicateDocumentError) as error:
    await _ingest(stack, HOUSING.encode(), 'copia.txt')

  assert error.value.duplicate_of == first.document.id
  assert len(await stack.repo.list_documents()) == 1


async def test_modified_document_replaces_old_chunks(
  stack: Stack, tmp_path: Path
) -> None:
  long_text = '\n\n'.join(
    f'Párrafo {i} sobre sanidad pública.' for i in range(40)
  )
  first = await _ingest(stack, long_text.encode(), 'programa.txt')

  outcome = await _ingest(stack, HOUSING.encode(), 'programa.txt')

  document = outcome.document
  assert outcome.action == 'updated'
  assert document.id == first.document.id
  assert document.ingested_at == first.document.ingested_at
  assert document.chunk_count < first.document.chunk_count
  assert stack.index.count(document.id) == document.chunk_count
  hits = await stack.retrieval.retrieve('sanidad')
  assert all('sanidad' not in p.chunk.text for p in hits.passages)
  copies = list((tmp_path / 'documents' / document.id).iterdir())
  assert [c.name for c in copies] == [f'{document.content_hash}.txt']


@pytest.mark.parametrize(
  ('filename', 'data', 'code'),
  [
    ('vacio.txt', b'   \n', IngestionErrorCode.EMPTY),
    ('roto.pdf', CORRUPTED_PDF, IngestionErrorCode.CORRUPTED),
    ('roto.docx', CORRUPTED_DOCX, IngestionErrorCode.CORRUPTED),
    ('escaneado.pdf', pdf_bytes([None, None]), IngestionErrorCode.SCANNED),
  ],
)
async def test_extraction_failures_are_persisted_without_points(
  stack: Stack, filename: str, data: bytes, code: IngestionErrorCode
) -> None:
  outcome = await _ingest(stack, data, filename)

  document = outcome.document
  assert outcome.action == 'failed'
  assert document.status is DocumentStatus.FAILED
  assert document.error_code is code
  assert document.error_message == ERROR_MESSAGES[code]
  assert document.chunk_count == 0
  assert stack.index.count(document.id) == 0
  assert await stack.repo.get(document.id) == document


async def test_failed_new_version_removes_previous_points(
  stack: Stack,
) -> None:
  first = await _ingest(stack, HOUSING.encode(), 'programa.txt')

  outcome = await _ingest(stack, b'  ', 'programa.txt')

  assert outcome.document.id == first.document.id
  assert outcome.document.status is DocumentStatus.FAILED
  assert stack.index.count() == 0


async def test_unsupported_and_too_large_are_rejected_before_storing(
  stack: Stack, tmp_path: Path
) -> None:
  with pytest.raises(UnsupportedFormatError):
    await _ingest(stack, b'PK\x03\x04 sheet', 'datos.xlsx')
  with pytest.raises(DocumentTooLargeError):
    await _ingest(stack, b'x' * 1_000_001, 'grande.txt')

  assert await stack.repo.list_documents() == []
  assert not (tmp_path / 'documents').exists() or not any(
    (tmp_path / 'documents').iterdir()
  )


class _BrokenEmbedder:
  space_id = 'hashing-256'
  dimension = 256

  def embed_passages(self, texts: object) -> list[list[float]]:
    raise RuntimeError('boom')

  def embed_query(self, text: str) -> list[float]:
    raise RuntimeError('boom')


async def test_embedding_failure_marks_failed_and_clears_points(
  stack: Stack,
) -> None:
  await _ingest(stack, HOUSING.encode(), 'programa.txt')
  stack.ingestion._embedder = _BrokenEmbedder()

  outcome = await _ingest(stack, b'Texto nuevo sobre empleo.', 'programa.txt')

  assert outcome.action == 'failed'
  assert outcome.document.error_code is IngestionErrorCode.EMBEDDING_FAILED
  assert stack.index.count() == 0


async def test_remove_deletes_points_row_and_managed_copy(
  stack: Stack, tmp_path: Path
) -> None:
  outcome = await _ingest(stack, HOUSING.encode(), 'programa.txt')

  await stack.ingestion.remove(outcome.document.id)

  assert stack.index.count() == 0
  assert await stack.repo.get(outcome.document.id) is None
  assert not (tmp_path / 'documents' / outcome.document.id).exists()
  with pytest.raises(DocumentNotFoundError):
    await stack.ingestion.remove(outcome.document.id)


async def test_original_file_is_never_touched(
  stack: Stack, tmp_path: Path
) -> None:
  original = write_fixture(tmp_path, 'original.txt', HOUSING.encode())
  before = (original.read_bytes(), os.stat(original).st_mode)

  outcome = await _ingest(stack, original.read_bytes(), original.name)
  await stack.ingestion.reindex(outcome.document.id, force=True)
  await stack.ingestion.remove(outcome.document.id)

  assert (original.read_bytes(), os.stat(original).st_mode) == before


async def test_reindex_skips_unchanged_unless_forced(stack: Stack) -> None:
  outcome = await _ingest(stack, HOUSING.encode(), 'programa.txt')
  embedded = stack.embedder.passages

  skipped = await stack.ingestion.reindex(outcome.document.id)
  forced = await stack.ingestion.reindex(outcome.document.id, force=True)

  assert skipped.action == 'unchanged'
  assert forced.action == 'updated'
  assert stack.embedder.passages > embedded
  assert stack.index.count() == outcome.document.chunk_count
  with pytest.raises(DocumentNotFoundError):
    await stack.ingestion.reindex('doc-missing')


async def test_model_change_marks_stale_and_reindex_moves_space(
  tmp_path: Path,
) -> None:
  old = await open_stack(tmp_path, dimension=256)
  outcome = await _ingest(old, HOUSING.encode(), 'programa.txt')
  await old.close()

  new = await open_stack(tmp_path, dimension=128)
  try:
    assert await new.ingestion.reconcile_embedding_space() == 1
    stale = await new.repo.get(outcome.document.id)
    assert stale is not None
    assert stale.status is DocumentStatus.STALE
    assert new.index.count() == 0

    moved = await new.ingestion.reindex(outcome.document.id)

    assert moved.action == 'updated'
    assert moved.document.status is DocumentStatus.INDEXED
    assert moved.document.embedding_space == 'hashing-128'
    assert new.index.count() == moved.document.chunk_count
    assert await new.ingestion.reconcile_embedding_space() == 0
  finally:
    await new.close()


async def test_restart_keeps_documents_searchable_without_reembedding(
  tmp_path: Path,
) -> None:
  first = await open_stack(tmp_path)
  await _ingest(first, HOUSING.encode(), 'programa.txt')
  await first.close()

  second = await open_stack(tmp_path)
  try:
    assert await second.ingestion.reconcile_embedding_space() == 0
    again = await _ingest(second, HOUSING.encode(), 'programa.txt')
    result = await second.retrieval.retrieve('vivienda pública')

    assert again.action == 'unchanged'
    assert second.embedder.passages == 0
    assert not result.empty
    assert 'vivienda' in result.passages[0].chunk.text
  finally:
    await second.close()
