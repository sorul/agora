"""Debate creation, history, management and read endpoints."""

import asyncio
from datetime import date
from typing import Annotated, Any, Literal
from uuid import uuid4

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError

from agora.api.dependencies import (
  get_app_settings,
  get_database,
  get_runner,
  get_settings_store,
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
  DebateHistoryEntryOut,
  DebateHistoryOut,
  DebateOut,
  DebateRenameIn,
)
from agora.config import Settings
from agora.debate.errors import UnknownPartyError
from agora.debate.models import (
  Debate,
  DebateConfig,
  DebateStatus,
  HistoryQuery,
  HistorySort,
)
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
from agora.search.service import search_capability_enabled
from agora.settings_store.service import SettingsStore

router = APIRouter(prefix='/api/debates', tags=['debates'])

NO_INDEXED_DOCUMENTS = (
  'No hay documentos indexados: sube al menos un documento para crear un '
  'debate.'
)
INACTIVE_PARTY = 'Partido no disponible: {}'
WEB_SEARCH_UNAVAILABLE = (
  'La búsqueda web no está disponible: no hay ningún proveedor de'
  ' búsqueda configurado.'
)
DEBATE_NOT_FOUND = 'Debate no encontrado.'
DELETE_NEEDS_CONFIRMATION = (
  'Confirma la eliminación del debate enviando confirm=true.'
)
DELETE_NEEDS_STOP = 'El debate no está detenido: detenlo antes de eliminarlo.'
# Paused, interrupted and awaiting-verification debates keep a resumable
# checkpoint, so they are stopped first, like running ones.
DELETABLE_STATUSES = frozenset(
  {
    DebateStatus.CREATED,
    DebateStatus.STOPPED,
    DebateStatus.FINISHED,
    DebateStatus.FAILED,
  }
)
HISTORY_MAX_LIMIT = 100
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
  store: Annotated[SettingsStore, Depends(get_settings_store)],
) -> DebateDefaultsOut:
  """The config a new debate gets for the fields it omits: the default
  model and the new-debate defaults of `/api/settings`.
  `web_search_available` says whether a debate may set
  `web_search_enabled` (a search provider is configured)."""
  return DebateDefaultsOut.of(
    DebateConfig(
      **store.new_debate_defaults(), model=default_profile(settings).id
    ),
    max_budget_cap_eur=runner.max_budget_eur,
    web_search_available=search_capability_enabled(settings),
  )


def _model_overrides(
  overrides: dict[str, Any],
  settings: Settings,
  preferred_words: int | None = None,
) -> dict[str, Any]:
  """Resolve the debate's model and check the words against its range.

  The chosen (or default) model is stored explicitly, and omitted words
  take `preferred_words` (the stored new-debate default) when the model
  allows it, else the model's default. Done here, not in `DebateConfig`,
  so stored configs outside a model's range keep loading.
  """
  profile: ModelProfile | None
  if 'model' in overrides:
    profile = find_available(settings, overrides['model'])
    if profile is None:
      raise _unprocessable(['body', 'config', 'model'], UNAVAILABLE_MODEL)
  else:
    profile = default_profile(settings)
  fallback = profile.default_words
  if preferred_words is not None and profile.allows_words(preferred_words):
    fallback = preferred_words
  words = overrides.get('max_words_per_intervention', fallback)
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
  store: Annotated[SettingsStore, Depends(get_settings_store)],
) -> DebateOut:
  """New debates only take catalog parties; stored debates with legacy
  parties stay readable. Omitted config fields take the new-debate
  defaults of `/api/settings`."""
  return await _create(
    database,
    write_lock,
    settings,
    store,
    question=body.question,
    party_ids=list(body.party_ids),
    overrides=body.config.overrides(),
  )


async def _create(
  database: aiosqlite.Connection,
  write_lock: asyncio.Lock,
  settings: Settings,
  store: SettingsStore,
  *,
  question: str,
  party_ids: list[str],
  overrides: dict[str, Any],
) -> DebateOut:
  """Validate and store a new `created` debate (creation and duplicate)."""
  # D5: a debate may opt in to web search only when a search provider
  # is configured (`AGORA_SEARCH_PROVIDER`, the global capability).
  if overrides.get('web_search_enabled') and not search_capability_enabled(
    settings
  ):
    raise _unprocessable(
      ['body', 'config', 'web_search_enabled'], WEB_SEARCH_UNAVAILABLE
    )
  overrides = _model_overrides(
    overrides, settings, store.override('max_words_per_intervention')
  )
  defaults = store.new_debate_defaults()
  del defaults['max_words_per_intervention']
  overrides = {**defaults, **overrides}
  try:
    config = DebateConfig(**overrides)
  except ValidationError as error:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      detail=[_config_error(e) for e in error.errors()],
    ) from None
  # Every debate is documentary: it needs at least one indexed document.
  if not any(
    d.status is DocumentStatus.INDEXED
    for d in await SqliteDocumentRepository(database).list_documents()
  ):
    raise _unprocessable(['body', 'config'], NO_INDEXED_DOCUMENTS)
  try:
    participants = await SqlitePersonaRepository(
      database
    ).list_participants_for(party_ids)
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
    topic=question,
    party_ids=tuple(party_ids),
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


@router.get('')
async def list_debates(
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
  settings: Annotated[Settings, Depends(get_app_settings)],
  q: Annotated[str | None, Query(max_length=200)] = None,
  party_ids: Annotated[list[str], Query(alias='party_id')] = [],  # noqa: B006
  statuses: Annotated[list[DebateStatus], Query(alias='status')] = [],  # noqa: B006
  created_from: date | None = None,
  created_to: date | None = None,
  sort: HistorySort = HistorySort.CREATED_AT,
  order: Literal['asc', 'desc'] = 'desc',
  limit: Annotated[int, Query(ge=1, le=HISTORY_MAX_LIMIT)] = 20,
  offset: Annotated[int, Query(ge=0)] = 0,
) -> DebateHistoryOut:
  """The debate history, read-only: never starts or resumes a debate."""
  page = await SqliteDebateRepository(database).list_history(
    HistoryQuery(
      search=(q or '').strip() or None,
      party_ids=tuple(party_ids),
      statuses=tuple(statuses),
      created_from=created_from,
      created_to=created_to,
      sort=sort,
      descending=order == 'desc',
      limit=limit,
      offset=offset,
    )
  )
  default_model = default_profile(settings).id
  return DebateHistoryOut(
    items=[
      DebateHistoryEntryOut.of(item, default_model=default_model)
      for item in page.items
    ],
    total=page.total,
    limit=limit,
    offset=offset,
  )


@router.patch('/{debate_id}')
async def rename_debate(
  debate_id: str,
  body: DebateRenameIn,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
  write_lock: Annotated[asyncio.Lock, Depends(get_write_lock)],
) -> DebateOut:
  """Rename the debate, whatever its status."""
  async with write_lock:
    debate = await SqliteDebateRepository(database).rename(
      debate_id, body.title
    )
  if debate is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, DEBATE_NOT_FOUND)
  return DebateOut.of(debate)


@router.delete('/{debate_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_debate(
  debate_id: str,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
  write_lock: Annotated[asyncio.Lock, Depends(get_write_lock)],
  runner: Annotated[DebateRunner, Depends(get_runner)],
  confirm: bool = False,
) -> None:
  """Delete a debate that is not live, with everything it owns.

  Needs `confirm=true`. Debates with a live task or a resumable state
  (running, pausing, paused, awaiting verification, interrupted) are
  refused: the moderator stops them first. A launch is exclusive with
  the deletion (`DebateRunner.delete`); the checkpoint cleanup after the
  commit is best effort.
  """
  if not confirm:
    raise HTTPException(status.HTTP_400_BAD_REQUEST, DELETE_NEEDS_CONFIRMATION)
  debates = SqliteDebateRepository(database)
  async with write_lock:
    if await debates.get(debate_id) is None:
      raise HTTPException(status.HTTP_404_NOT_FOUND, DEBATE_NOT_FOUND)
    deleted = await runner.delete(
      debate_id,
      lambda: debates.delete(debate_id, statuses=DELETABLE_STATUSES),
    )
  if not deleted:
    raise HTTPException(status.HTTP_409_CONFLICT, DELETE_NEEDS_STOP)


@router.post('/{debate_id}/duplicate', status_code=status.HTTP_201_CREATED)
async def duplicate_debate(
  debate_id: str,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
  write_lock: Annotated[asyncio.Lock, Depends(get_write_lock)],
  settings: Annotated[Settings, Depends(get_app_settings)],
  store: Annotated[SettingsStore, Depends(get_settings_store)],
) -> DebateOut:
  """A new `created` debate with the same question, parties and config
  (never its memory, interventions or verification results), validated
  like a new one."""
  source = await SqliteDebateRepository(database).get(debate_id)
  if source is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, DEBATE_NOT_FOUND)
  return await _create(
    database,
    write_lock,
    settings,
    store,
    question=source.topic,
    party_ids=list(source.party_ids),
    overrides=source.config.model_dump(exclude_none=True),
  )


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
    raise HTTPException(status.HTTP_404_NOT_FOUND, DEBATE_NOT_FOUND)
  return detail


@router.get('/{debate_id}/challenges')
async def list_debate_challenges(
  debate_id: str,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
) -> list[ChallengeOut]:
  """The debate's direct challenges between parties, oldest first."""
  if await SqliteDebateRepository(database).get(debate_id) is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, DEBATE_NOT_FOUND)
  return await load_challenges(database, debate_id)


@router.get('/{debate_id}/diagnostics')
async def get_debate_diagnostics(
  debate_id: str,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
) -> DebateDiagnosticsOut:
  """Moderator diagnostics: token usage and cost per agent and purpose,
  cache counters and the latest coordinator decisions and warnings."""
  if await SqliteDebateRepository(database).get(debate_id) is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, DEBATE_NOT_FOUND)
  return await load_diagnostics(database, debate_id)
