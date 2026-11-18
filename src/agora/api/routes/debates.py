"""Debate creation and read endpoints."""

import asyncio
from typing import Annotated, Any
from uuid import uuid4

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError

from agora.api.dependencies import (
  get_app_settings,
  get_database,
  get_write_lock,
)
from agora.api.queries import load_debate_detail
from agora.api.schemas import (
  DebateCreateIn,
  DebateDefaultsOut,
  DebateDetailOut,
  DebateOut,
)
from agora.config import Settings
from agora.debate.errors import UnknownPartyError
from agora.debate.models import Debate, DebateConfig
from agora.knowledge.models import DocumentStatus
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.personas.errors import PartyNotFoundError

router = APIRouter(prefix='/api/debates', tags=['debates'])

NO_INDEXED_DOCUMENTS = 'No hay documentos indexados para el modo documental.'
INACTIVE_PARTY = 'Partido no disponible en el catálogo activo: {}'


def _unprocessable(loc: list[str | int], message: str) -> HTTPException:
  return HTTPException(
    status.HTTP_422_UNPROCESSABLE_CONTENT,
    detail=[{'loc': loc, 'msg': message, 'type': 'value_error'}],
  )


@router.get('/defaults')
async def debate_defaults() -> DebateDefaultsOut:
  return DebateDefaultsOut.of(DebateConfig())


@router.post('', status_code=status.HTTP_201_CREATED)
async def create_debate(
  body: DebateCreateIn,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
  write_lock: Annotated[asyncio.Lock, Depends(get_write_lock)],
  settings: Annotated[Settings, Depends(get_app_settings)],
) -> DebateOut:
  """New debates only take parties of the active catalog; stored debates
  with parties of another catalog stay readable."""
  overrides = body.config.overrides()
  if overrides.get('web_search_enabled'):
    raise _unprocessable(
      ['body', 'config', 'web_search_enabled'],
      'La búsqueda web todavía no está disponible.',
    )
  try:
    config = DebateConfig(**overrides)
  except ValidationError as error:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      detail=[_config_error(e) for e in error.errors()],
    ) from None
  if config.grounding_mode == 'documentary' and not any(
    d.status is DocumentStatus.INDEXED
    for d in await SqliteDocumentRepository(database).list_documents()
  ):
    raise _unprocessable(
      ['body', 'config', 'grounding_mode'], NO_INDEXED_DOCUMENTS
    )
  try:
    participants = await SqlitePersonaRepository(
      database
    ).list_participants_for(body.party_ids)
  except PartyNotFoundError as error:
    raise _unprocessable(
      ['body', 'party_ids'], f'Partido desconocido: {error}'
    ) from None
  for participant in participants:
    if not participant.party.in_catalog(settings.persona_catalog):
      raise _unprocessable(
        ['body', 'party_ids'], INACTIVE_PARTY.format(participant.party.id)
      )
  debate = Debate(
    id=uuid4().hex,
    topic=body.question,
    party_ids=tuple(body.party_ids),
    config=config,
  )
  try:
    async with write_lock:
      await SqliteDebateRepository(database).add(debate)
  except UnknownPartyError as error:
    raise _unprocessable(
      ['body', 'party_ids'], f'Partido desconocido: {error}'
    ) from None
  return DebateOut.of(debate)


def _config_error(error: Any) -> dict[str, Any]:
  return {
    'loc': ['body', 'config', *error['loc']],
    'msg': error['msg'],
    'type': error['type'],
  }


@router.get('/{debate_id}')
async def get_debate(
  debate_id: str,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
) -> DebateDetailOut:
  detail = await load_debate_detail(database, debate_id)
  if detail is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, 'Debate no encontrado.')
  return detail
