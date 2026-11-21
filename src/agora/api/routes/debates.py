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
  get_runner,
  get_write_lock,
)
from agora.api.queries import (
  load_challenges,
  load_debate_detail,
  load_diagnostics,
)
from agora.api.schemas import (
  ChallengeOut,
  DebateCreateIn,
  DebateDefaultsOut,
  DebateDetailOut,
  DebateDiagnosticsOut,
  DebateOut,
)
from agora.config import Settings
from agora.debate.errors import UnknownPartyError
from agora.debate.models import Debate, DebateConfig, GroundingMode
from agora.knowledge.models import DocumentStatus
from agora.llm.catalog import ModelProfile, default_profile, find_available
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.personas.errors import PartyNotFoundError
from agora.personas.seed import active_party_ids

router = APIRouter(prefix='/api/debates', tags=['debates'])

# New debates are grounded in documents unless the caller says otherwise.
# Deliberately not the `DebateConfig` default: stored configs from before
# Phase 2 lack the field and must keep loading as `simulation`.
NEW_DEBATE_GROUNDING_MODE: GroundingMode = 'documentary'
# Same pattern: new debates pause after each intervention so the moderator
# can read; `DebateConfig` itself defaults to off for stored configs.
NEW_DEBATE_PAUSE_AFTER_EACH_INTERVENTION = True
NO_INDEXED_DOCUMENTS = 'No hay documentos indexados para el modo documental.'
INACTIVE_PARTY = 'Partido no disponible: {}'
UNAVAILABLE_MODEL = 'El modelo seleccionado no está disponible.'
WORDS_OUT_OF_RANGE = (
  'Con {label}, las palabras por intervención deben estar entre'
  ' {min_words} y {max_words}.'
)


def _unprocessable(loc: list[str | int], message: str) -> HTTPException:
  return HTTPException(
    status.HTTP_422_UNPROCESSABLE_CONTENT,
    detail=[{'loc': loc, 'msg': message, 'type': 'value_error'}],
  )


@router.get('/defaults')
async def debate_defaults(
  runner: Annotated[DebateRunner, Depends(get_runner)],
  settings: Annotated[Settings, Depends(get_app_settings)],
) -> DebateDefaultsOut:
  profile = default_profile(settings)
  return DebateDefaultsOut.of(
    DebateConfig(
      model=profile.id,
      max_words_per_intervention=profile.default_words,
      grounding_mode=NEW_DEBATE_GROUNDING_MODE,
      pause_after_each_intervention=NEW_DEBATE_PAUSE_AFTER_EACH_INTERVENTION,
    ),
    max_budget_cap_eur=runner.max_budget_eur,
  )


def _model_overrides(
  overrides: dict[str, Any], settings: Settings
) -> dict[str, Any]:
  """Resolve the debate's model and check the words against its range.

  The chosen (or default) model is stored explicitly, and omitted words
  take its default. Done here, not in `DebateConfig`, so stored configs
  outside a model's range keep loading.
  """
  profile: ModelProfile | None
  if 'model' in overrides:
    profile = find_available(settings, overrides['model'])
    if profile is None:
      raise _unprocessable(['body', 'config', 'model'], UNAVAILABLE_MODEL)
  else:
    profile = default_profile(settings)
  words = overrides.get('max_words_per_intervention', profile.default_words)
  if not profile.allows_words(words):
    raise _unprocessable(
      ['body', 'config', 'max_words_per_intervention'],
      WORDS_OUT_OF_RANGE.format(
        label=profile.label,
        min_words=profile.min_words,
        max_words=profile.max_words,
      ),
    )
  return {
    **overrides,
    'model': profile.id,
    'max_words_per_intervention': words,
  }


@router.post('', status_code=status.HTTP_201_CREATED)
async def create_debate(
  body: DebateCreateIn,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
  write_lock: Annotated[asyncio.Lock, Depends(get_write_lock)],
  settings: Annotated[Settings, Depends(get_app_settings)],
) -> DebateOut:
  """New debates only take catalog parties; stored debates with legacy
  parties stay readable."""
  overrides = body.config.overrides()
  if overrides.get('web_search_enabled'):
    raise _unprocessable(
      ['body', 'config', 'web_search_enabled'],
      'La búsqueda web todavía no está disponible.',
    )
  overrides = _model_overrides(overrides, settings)
  overrides.setdefault('grounding_mode', NEW_DEBATE_GROUNDING_MODE)
  overrides.setdefault(
    'pause_after_each_intervention', NEW_DEBATE_PAUSE_AFTER_EACH_INTERVENTION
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
  active = active_party_ids()
  for participant in participants:
    if participant.party.id not in active:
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
  runner: Annotated[DebateRunner, Depends(get_runner)],
) -> DebateDetailOut:
  detail = await load_debate_detail(
    database,
    debate_id,
    live_committed_eur=runner.committed_eur(debate_id),
    max_budget_cap_eur=runner.max_budget_eur,
  )
  if detail is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, 'Debate no encontrado.')
  return detail


@router.get('/{debate_id}/challenges')
async def list_debate_challenges(
  debate_id: str,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
) -> list[ChallengeOut]:
  """The debate's direct challenges between parties, oldest first."""
  if await SqliteDebateRepository(database).get(debate_id) is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, 'Debate no encontrado.')
  return await load_challenges(database, debate_id)


@router.get('/{debate_id}/diagnostics')
async def get_debate_diagnostics(
  debate_id: str,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
) -> DebateDiagnosticsOut:
  """Moderator diagnostics: token usage and cost per agent and purpose,
  cache counters and the latest coordinator decisions and warnings."""
  if await SqliteDebateRepository(database).get(debate_id) is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, 'Debate no encontrado.')
  return await load_diagnostics(database, debate_id)
