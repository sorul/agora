"""Local document management: upload, list, reindex, delete, passages.

Ingestion happens only here, never during a debate. Listing reads SQLite
directly, so it never builds the knowledge runtime (or loads the model);
the other endpoints check that the document exists before building it.

Status codes: an upload answers 201 when it created or updated a
document and 200 when it was `unchanged` or `failed`; a failure
(empty, corrupted, scanned, embedding/index error) is a persisted
document state, not a request error, so it is returned with
`action='failed'` and listed. Unsupported formats (415), oversize
uploads (413) and duplicates (409) store nothing.

Temporal metadata (`publication_date`, `effective_date`,
`document_version`, `source_title`) is optional on upload and edited with
`PATCH /{id}/metadata`; invalid values answer 422 before anything is
stored. Editing metadata never re-embeds nor touches the vector index.
"""

from pathlib import PurePosixPath
from typing import Annotated, Any

import aiosqlite
from fastapi import (
  APIRouter,
  Depends,
  File,
  Form,
  HTTPException,
  Response,
  UploadFile,
  status,
)

from agora.api.dependencies import get_database, get_knowledge
from agora.api.routes.debates import INACTIVE_PARTY
from agora.api.schemas import (
  ChunkOut,
  DocumentIngestOut,
  DocumentMetadataIn,
  DocumentOut,
)
from agora.knowledge.errors import (
  DocumentNotFoundError,
  DocumentTooLargeError,
  DuplicateDocumentError,
  KnowledgeUnavailableError,
  ManagedCopyMissingError,
  UnsupportedFormatError,
)
from agora.knowledge.extraction.detect import format_for_filename
from agora.knowledge.ingestion import ERROR_MESSAGES, IngestionOutcome
from agora.knowledge.metadata import MetadataFieldError, parse_metadata
from agora.knowledge.models import Document, IngestionErrorCode, SourceType
from agora.knowledge.runtime import KnowledgeRuntime
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.personas.seed import active_party_ids

router = APIRouter(prefix='/api/documents', tags=['documents'])

Database = Annotated[aiosqlite.Connection, Depends(get_database)]
Knowledge = Annotated[KnowledgeRuntime, Depends(get_knowledge)]

NOT_FOUND = 'Documento no encontrado.'
UNAVAILABLE = (
  'El índice de documentos no está disponible: no se pudo cargar el modelo '
  'de embeddings local o el índice vectorial.'
)
MISSING_COPY = (
  'La copia gestionada del documento ya no existe; vuelve a subirlo.'
)
DUPLICATE = 'Este contenido ya está guardado como otro documento.'


def _unprocessable(loc: list[str | int], message: str) -> HTTPException:
  return HTTPException(
    status.HTTP_422_UNPROCESSABLE_CONTENT,
    detail=[{'loc': loc, 'msg': message, 'type': 'value_error'}],
  )


def unavailable() -> HTTPException:
  return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE)


def sanitize_filename(raw: str | None) -> str:
  """The basename only (no directories, either separator); empty when
  nothing usable is left."""
  name = PurePosixPath((raw or '').replace('\\', '/')).name.strip()
  return '' if name in ('.', '..') else name


async def _document_out(
  database: aiosqlite.Connection, document: Document
) -> DocumentOut:
  corpus = await SqliteDocumentRepository(database).list_documents()
  return DocumentOut.of(document, corpus)


async def require_active_party(
  database: aiosqlite.Connection, party_id: str | None
) -> str | None:
  """The trimmed `party_id` (blank is `None`); `422` (`loc ['body',
  'party_id']`) when it is unknown or not an active party."""
  party_id = (party_id or '').strip() or None
  if party_id is None:
    return None
  party = await SqlitePersonaRepository(database).get_party(party_id)
  if party is None:
    raise _unprocessable(
      ['body', 'party_id'], f'Partido desconocido: {party_id}'
    )
  if party.id not in active_party_ids():
    raise _unprocessable(['body', 'party_id'], INACTIVE_PARTY.format(party_id))
  return party_id


async def ingest_out(
  database: aiosqlite.Connection, outcome: IngestionOutcome
) -> DocumentIngestOut:
  return DocumentIngestOut(
    action=outcome.action,
    document=await _document_out(database, outcome.document),
  )


def _metadata(raw: dict[str, object], location: str) -> dict[str, Any]:
  try:
    return parse_metadata(raw)
  except MetadataFieldError as error:
    raise _unprocessable([location, error.field], error.message) from None


async def _require(
  database: aiosqlite.Connection, document_id: str
) -> Document:
  document = await SqliteDocumentRepository(database).get(document_id)
  if document is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
  return document


@router.get('')
async def list_documents(database: Database) -> list[DocumentOut]:
  documents = await SqliteDocumentRepository(database).list_documents()
  return [DocumentOut.of(d, documents) for d in documents]


@router.post(
  '',
  status_code=status.HTTP_201_CREATED,
  responses={200: {'model': DocumentIngestOut}},
)
async def upload_document(
  response: Response,
  database: Database,
  knowledge: Knowledge,
  file: Annotated[UploadFile, File()],
  party_id: Annotated[str | None, Form()] = None,
  source_type: Annotated[SourceType | None, Form()] = None,
  publication_date: Annotated[str | None, Form()] = None,
  effective_date: Annotated[str | None, Form()] = None,
  document_version: Annotated[str | None, Form()] = None,
  source_title: Annotated[str | None, Form()] = None,
) -> DocumentIngestOut:
  filename = sanitize_filename(file.filename)
  if not filename:
    raise _unprocessable(['body', 'file'], 'El archivo no tiene nombre.')
  # A blank or omitted form field keeps what is stored (clear with PATCH).
  sent = {
    'publication_date': publication_date,
    'effective_date': effective_date,
    'document_version': document_version,
    'source_title': source_title,
  }
  metadata = {
    field: value
    for field, value in _metadata(
      {k: v for k, v in sent.items() if v is not None}, 'body'
    ).items()
    if value is not None
  }
  # Only this explicit field associates a document with a party; the
  # filename is never used to infer one.
  party_id = await require_active_party(database, party_id)
  try:
    format_for_filename(filename)
  except UnsupportedFormatError:
    raise HTTPException(
      status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
      ERROR_MESSAGES[IngestionErrorCode.UNSUPPORTED],
    ) from None
  limit = knowledge.settings.max_upload_bytes
  # Never hold more than the limit (plus one byte to detect excess).
  data = await file.read(limit + 1)
  if len(data) > limit:
    raise too_large()
  try:
    outcome = await knowledge.ingest(
      data,
      filename,
      party_id=party_id,
      source_type=source_type
      or ('party_program' if party_id is not None else 'reference'),
      metadata=metadata,
    )
  except KnowledgeUnavailableError:
    raise unavailable() from None
  except DocumentTooLargeError:
    raise too_large() from None
  except UnsupportedFormatError:
    raise HTTPException(
      status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
      ERROR_MESSAGES[IngestionErrorCode.UNSUPPORTED],
    ) from None
  except DuplicateDocumentError as error:
    raise HTTPException(
      status.HTTP_409_CONFLICT,
      detail=_duplicate_detail(error.duplicate_of),
    ) from None
  if outcome.action in ('unchanged', 'failed'):
    response.status_code = status.HTTP_200_OK
  return await ingest_out(database, outcome)


def too_large() -> HTTPException:
  return HTTPException(
    status.HTTP_413_CONTENT_TOO_LARGE,
    ERROR_MESSAGES[IngestionErrorCode.TOO_LARGE],
  )


def _duplicate_detail(duplicate_of: str) -> dict[str, Any]:
  return {'msg': DUPLICATE, 'type': 'duplicate', 'duplicate_of': duplicate_of}


@router.post('/{document_id}/reindex')
async def reindex_document(
  document_id: str,
  database: Database,
  knowledge: Knowledge,
  force: bool = False,
) -> DocumentIngestOut:
  await _require(database, document_id)
  try:
    outcome = await knowledge.reindex(document_id, force=force)
  except KnowledgeUnavailableError:
    raise unavailable() from None
  except DocumentNotFoundError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND) from None
  except ManagedCopyMissingError:
    raise HTTPException(status.HTTP_410_GONE, MISSING_COPY) from None
  return await ingest_out(database, outcome)


@router.patch('/{document_id}/metadata')
async def update_document_metadata(
  document_id: str,
  body: DocumentMetadataIn,
  database: Database,
  knowledge: Knowledge,
) -> DocumentOut:
  """Edit only the temporal metadata; filename, party and source type
  (hence ids, chunk ids and citations) never change and nothing is
  re-embedded."""
  await _require(database, document_id)
  values = _metadata(body.model_dump(exclude_unset=True), 'body')
  document = await knowledge.update_metadata(document_id, values)
  if document is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
  return await _document_out(database, document)


@router.delete('/{document_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
  document_id: str, database: Database, knowledge: Knowledge
) -> None:
  await _require(database, document_id)
  try:
    await knowledge.remove(document_id)
  except KnowledgeUnavailableError:
    raise unavailable() from None
  except DocumentNotFoundError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND) from None


@router.get('/{document_id}/chunks/{chunk_id}')
async def get_chunk(
  document_id: str, chunk_id: str, database: Database, knowledge: Knowledge
) -> ChunkOut:
  document = await _require(database, document_id)
  try:
    chunk = await knowledge.get_chunk(chunk_id)
  except KnowledgeUnavailableError:
    raise unavailable() from None
  if chunk is None or chunk.document_id != document_id:
    raise HTTPException(status.HTTP_404_NOT_FOUND, 'Fragmento no encontrado.')
  return ChunkOut.of(chunk, document.filename)
