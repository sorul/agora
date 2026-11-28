"""External sources of a debate and their explicit promotion to the
local corpus.

External evidence lives in `external_sources`, never in the RAG index.
`POST .../promote` is the only way one becomes a local document, and
only with `confirm: true` (the user's explicit decision). The document
is built from the stored excerpt alone (Agora never downloads the page)
and goes through the normal ingestion pipeline (`KnowledgeRuntime.
ingest`: dedupe, managed copy, Markdown extraction, chunking, embedding,
index). It is marked `origin` `web` with the source URL and `origin_ref`
`<debate_id>/<source_id>`, so each debate source is promoted at most
once while its document exists (`409` otherwise). The external source
row is never modified.
"""

import contextlib
from typing import Annotated, Any

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Response, status

from agora.api.dependencies import get_database, get_knowledge
from agora.api.routes.documents import (
  ingest_out,
  require_active_party,
  sanitize_filename,
  too_large,
  unavailable,
)
from agora.api.schemas import (
  DocumentIngestOut,
  ExternalSourceOut,
  ExternalSourcePromoteIn,
)
from agora.knowledge.errors import (
  DocumentTooLargeError,
  DuplicateDocumentError,
  KnowledgeUnavailableError,
)
from agora.knowledge.metadata import MetadataFieldError, parse_metadata
from agora.knowledge.models import SOURCE_TITLE_MAX_CHARS, citation_excerpt
from agora.knowledge.runtime import KnowledgeRuntime
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)
from agora.persistence.sqlite.external_source_repository import (
  SqliteExternalSourceRepository,
)
from agora.search.models import ExternalSource

router = APIRouter(prefix='/api/debates', tags=['external-sources'])

Database = Annotated[aiosqlite.Connection, Depends(get_database)]
Knowledge = Annotated[KnowledgeRuntime, Depends(get_knowledge)]

DEBATE_NOT_FOUND = 'Debate no encontrado.'
SOURCE_NOT_FOUND = 'Fuente externa no encontrada en este debate.'
CONFIRMATION_REQUIRED = (
  'Confirma explícitamente que quieres añadir esta fuente externa al '
  'corpus local (confirm: true).'
)
ALREADY_PROMOTED = 'Esta fuente externa ya está en el corpus local.'

SOURCE_KIND_LABELS = {
  'primary_source': 'Fuente primaria',
  'official_statistics': 'Estadística oficial',
  'legislation': 'Legislación',
  'party_publication': 'Publicación de un partido',
  'journalism': 'Periodismo',
  'opinion': 'Opinión',
  'unknown': 'Tipo desconocido',
}
"""Spanish labels of `SourceKind`, written into a promoted document."""


def origin_ref(debate_id: str, source_id: str) -> str:
  return f'{debate_id}/{source_id}'


async def _require_debate(
  database: aiosqlite.Connection, debate_id: str
) -> None:
  if await SqliteDebateRepository(database).get(debate_id) is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, DEBATE_NOT_FOUND)


@router.get('/{debate_id}/external-sources')
async def list_external_sources(
  debate_id: str, database: Database
) -> list[ExternalSourceOut]:
  """The debate's stored external sources (first retrieval order),
  whether each was promoted to the local corpus, who searched for it and
  who cited it."""
  await _require_debate(database, debate_id)
  repository = SqliteExternalSourceRepository(database)
  sources = await repository.list_sources(debate_id)
  retrieved: dict[str, list[str]] = {}
  for search in await repository.list_searches(debate_id):
    for source_id in search.source_ids:
      agents = retrieved.setdefault(source_id, [])
      if search.agent_id not in agents:
        agents.append(search.agent_id)
  cited = await repository.cited_by(debate_id)
  documents = SqliteDocumentRepository(database)
  listed = []
  for source in sources:
    document = await documents.find_by_origin_ref(
      origin_ref(debate_id, source.source_id)
    )
    listed.append(
      _source_out(
        source,
        None if document is None else document.id,
        retrieved_by=retrieved.get(source.source_id, []),
        cited_by=cited.get(source.source_id, []),
      )
    )
  return listed


@router.post(
  '/{debate_id}/external-sources/{source_id}/promote',
  status_code=status.HTTP_201_CREATED,
  responses={200: {'model': DocumentIngestOut}},
)
async def promote_external_source(
  debate_id: str,
  source_id: str,
  body: ExternalSourcePromoteIn,
  response: Response,
  database: Database,
  knowledge: Knowledge,
) -> DocumentIngestOut:
  """Add one stored external source to the local corpus.

  `400` without `confirm: true`; `404` unknown debate or source; `422`
  unknown or inactive `party_id`; `409` already promoted (`detail.type`
  `already_promoted`, `document_id`) or same content stored as another
  document (`duplicate`); `201` created, `200` when ingestion `failed`
  (persisted like an upload failure); `503` knowledge unavailable."""
  if not body.confirm:
    raise HTTPException(status.HTTP_400_BAD_REQUEST, CONFIRMATION_REQUIRED)
  await _require_debate(database, debate_id)
  found = await SqliteExternalSourceRepository(database).get_sources(
    debate_id, [source_id]
  )
  if not found:
    raise HTTPException(status.HTTP_404_NOT_FOUND, SOURCE_NOT_FOUND)
  source = found[0]
  party_id = await require_active_party(database, body.party_id)
  ref = origin_ref(debate_id, source.source_id)
  existing = await SqliteDocumentRepository(database).find_by_origin_ref(ref)
  if existing is not None:
    raise _already_promoted(existing.id)
  filename = sanitize_filename(f'web-{debate_id[:8]}-{source.source_id}.md')
  try:
    outcome = await knowledge.ingest(
      promoted_markdown(source).encode('utf-8'),
      filename,
      party_id=party_id,
      source_type='reference',
      metadata=_metadata(source),
      origin='web',
      origin_url=source.url,
      origin_ref=ref,
    )
  except KnowledgeUnavailableError:
    raise unavailable() from None
  except DocumentTooLargeError:
    raise too_large() from None
  except DuplicateDocumentError as error:
    raise HTTPException(
      status.HTTP_409_CONFLICT,
      detail={
        'msg': 'Este contenido ya está guardado como otro documento.',
        'type': 'duplicate',
        'duplicate_of': error.duplicate_of,
      },
    ) from None
  if outcome.action == 'unchanged':
    # A concurrent promotion of the same source stored it first.
    raise _already_promoted(outcome.document.id)
  if outcome.action == 'failed':
    response.status_code = status.HTTP_200_OK
  return await ingest_out(database, outcome)


def _already_promoted(document_id: str) -> HTTPException:
  return HTTPException(
    status.HTTP_409_CONFLICT,
    detail={
      'msg': ALREADY_PROMOTED,
      'type': 'already_promoted',
      'document_id': document_id,
    },
  )


def _source_out(
  source: ExternalSource,
  document_id: str | None,
  *,
  retrieved_by: list[str] | None = None,
  cited_by: list[str] | None = None,
) -> ExternalSourceOut:
  return ExternalSourceOut(
    source_id=source.source_id,
    url=source.url,
    title=source.title,
    publisher=source.publisher,
    published_date=source.published_date,
    retrieved_at=source.retrieved_at,
    excerpt=source.excerpt,
    source_kind=source.source_kind,
    promoted=document_id is not None,
    document_id=document_id,
    retrieved_by=retrieved_by or [],
    cited_by=cited_by or [],
  )


def _metadata(source: ExternalSource) -> dict[str, Any]:
  """Document metadata from what the source really has: its title and
  publication date when known, never invented."""
  values: dict[str, Any] = {}
  if source.published_date is not None:
    values['publication_date'] = source.published_date
  if source.title:
    title = citation_excerpt(source.title, SOURCE_TITLE_MAX_CHARS)
    # An unusable title is left unset, as on an upload.
    with contextlib.suppress(MetadataFieldError):
      values.update(parse_metadata({'source_title': title}))
  return {k: v for k, v in values.items() if v is not None}


def promoted_markdown(source: ExternalSource) -> str:
  """The promoted document: a provenance header and the stored excerpt
  (deterministic, so a repeated promotion has the same bytes)."""
  published = (
    'no disponible'
    if source.published_date is None
    else source.published_date.isoformat()
  )
  kind = SOURCE_KIND_LABELS.get(source.source_kind, source.source_kind)
  lines = [
    f'# {source.title or source.url}',
    '',
    'Fuente externa obtenida mediante búsqueda web durante un debate y '
    'añadida al corpus local por decisión explícita del usuario. Ágora no '
    'descargó la página: este documento contiene solo el extracto guardado '
    'al recuperarla.',
    '',
    f'- URL: {source.url}',
    f'- Editor: {source.publisher}',
    f'- Fecha de publicación: {published}',
    f'- Consultado el: {source.retrieved_at.isoformat()}',
    f'- Tipo de fuente: {kind}',
    '',
    '## Extracto',
    '',
    source.excerpt,
    '',
  ]
  return '\n'.join(lines)
