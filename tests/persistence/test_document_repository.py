from datetime import UTC, datetime
from pathlib import Path

import aiosqlite
import pytest

from agora.knowledge.errors import DocumentNotFoundError
from agora.knowledge.models import (
  Document,
  DocumentFormat,
  DocumentStatus,
  IngestionErrorCode,
  content_hash,
  document_id_for,
)
from agora.knowledge.ports import DocumentRepository
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)

T0 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
T_EDIT = datetime(2026, 6, 2, tzinfo=UTC)


def make_document(filename: str, **overrides: object) -> Document:
  party_id = overrides.pop('party_id', 'pfn')
  data: dict[str, object] = {
    'id': document_id_for(filename, party_id),  # type: ignore[arg-type]
    'filename': filename,
    'party_id': party_id,
    'source_type': 'party_program',
    'format': DocumentFormat.PDF,
    'content_hash': content_hash(filename.encode()),
    'status': DocumentStatus.INDEXED,
    'page_count': 12,
    'chunk_count': 30,
    'embedding_space': 'multilingual-e5-small-384',
    'ingested_at': T0,
    'updated_at': T0,
  }
  data.update(overrides)
  return Document.model_validate(data)


@pytest.fixture
def repository(conn: aiosqlite.Connection) -> SqliteDocumentRepository:
  return SqliteDocumentRepository(conn)


def test_implements_port(repository: SqliteDocumentRepository) -> None:
  port: DocumentRepository = repository

  assert port is repository


async def test_round_trips_documents(
  repository: SqliteDocumentRepository,
) -> None:
  indexed = make_document('programa.pdf')
  failed = make_document(
    'notas.txt',
    party_id=None,
    source_type='reference',
    format=DocumentFormat.TXT,
    status=DocumentStatus.FAILED,
    error_code=IngestionErrorCode.EMPTY,
    error_message='El documento está vacío.',
    page_count=None,
    chunk_count=0,
    embedding_space=None,
  )

  await repository.save(indexed)
  await repository.save(failed)

  assert await repository.get(indexed.id) == indexed
  assert await repository.get(failed.id) == failed
  assert await repository.get('doc-missing') is None


async def test_save_replaces_existing_row(
  repository: SqliteDocumentRepository,
) -> None:
  pending = make_document('programa.pdf', status=DocumentStatus.PENDING)
  await repository.save(pending)

  indexed = pending.model_copy(
    update={'status': DocumentStatus.INDEXED, 'chunk_count': 5}
  )
  await repository.save(indexed)

  assert await repository.get(pending.id) == indexed
  assert await repository.list_documents() == [indexed]


async def test_lists_by_filename_and_finds_by_hash(
  repository: SqliteDocumentRepository,
) -> None:
  shared = content_hash(b'same bytes')
  b = make_document('b.pdf', content_hash=shared)
  a = make_document('a.pdf', party_id='ufs', content_hash=shared)
  c = make_document('c.pdf')
  for document in (b, c, a):
    await repository.save(document)

  assert [d.filename for d in await repository.list_documents()] == [
    'a.pdf',
    'b.pdf',
    'c.pdf',
  ]
  assert await repository.find_by_hash(shared) == [a, b]
  assert await repository.find_by_hash(content_hash(b'other')) == []


async def test_delete(repository: SqliteDocumentRepository) -> None:
  document = make_document('programa.pdf')
  await repository.save(document)

  await repository.delete(document.id)

  assert await repository.get(document.id) is None
  with pytest.raises(DocumentNotFoundError):
    await repository.delete(document.id)


async def test_mark_stale_except_only_touches_other_spaces(
  repository: SqliteDocumentRepository,
) -> None:
  current = make_document('actual.pdf', embedding_space='space-new')
  old = make_document('viejo.pdf', embedding_space='space-old')
  failed = make_document(
    'fallido.pdf',
    status=DocumentStatus.FAILED,
    error_code=IngestionErrorCode.CORRUPTED,
    embedding_space=None,
  )
  for document in (current, old, failed):
    await repository.save(document)

  changed = await repository.mark_stale_except('space-new')

  assert changed == 1
  assert await repository.get(current.id) == current
  assert await repository.get(failed.id) == failed
  stale = await repository.get(old.id)
  assert stale is not None
  assert stale.status is DocumentStatus.STALE
  assert stale.embedding_space == 'space-old'
  assert stale.updated_at > T0
  assert await repository.mark_stale_except('space-new') == 0


async def test_documents_survive_restart(tmp_path: Path) -> None:
  path = tmp_path / 'agora.db'
  document = make_document('programa.pdf')
  conn = await open_database(path)
  await apply_migrations(conn)
  await SqliteDocumentRepository(conn).save(document)
  await conn.close()

  reopened = await open_database(path)
  try:
    await apply_migrations(reopened)
    loaded = await SqliteDocumentRepository(reopened).get(document.id)
  finally:
    await reopened.close()

  assert loaded == document


async def test_metadata_is_only_written_by_update_metadata(
  repository: SqliteDocumentRepository,
) -> None:
  document = make_document('programa.pdf', publication_date='2023-05-10')
  await repository.save(document)

  updated = await repository.update_metadata(
    document.id,
    {'document_version': 'v2', 'source_title': 'Programa'},
    updated_at=T_EDIT,
  )
  # A later ingestion save (fresh object, no metadata) keeps it.
  await repository.save(make_document('programa.pdf', chunk_count=31))
  stored = await repository.get(document.id)
  cleared = await repository.update_metadata(
    document.id, {'publication_date': None}, updated_at=T_EDIT
  )
  missing = await repository.update_metadata(
    'doc-missing', {'document_version': 'v1'}, updated_at=T_EDIT
  )

  assert updated is not None
  assert updated.publication_date is not None
  assert updated.publication_date.isoformat() == '2023-05-10'
  assert updated.metadata_updated_at == T_EDIT
  assert stored is not None
  assert stored.chunk_count == 31
  assert stored.document_version == 'v2'
  assert stored.source_key == 'programa'
  assert cleared is not None
  assert cleared.publication_date is None
  assert cleared.document_version == 'v2'
  assert missing is None
  with pytest.raises(ValueError):
    await repository.update_metadata(
      document.id, {'filename': 'x.pdf'}, updated_at=T_EDIT
    )
