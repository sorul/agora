"""Parties of the active catalog with their simulated spokesperson."""

from typing import Annotated

import aiosqlite
from fastapi import APIRouter, Depends

from agora.api.dependencies import get_app_settings, get_database
from agora.api.schemas import PartyOut
from agora.config import Settings
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository

router = APIRouter(prefix='/api', tags=['parties'])


@router.get('/parties')
async def list_parties(
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
  settings: Annotated[Settings, Depends(get_app_settings)],
) -> list[PartyOut]:
  """Only the active catalog, in catalog order; parties of other catalogs
  stay stored for historical debates but are not offered."""
  repository = SqlitePersonaRepository(database)
  parties = await repository.list_parties(
    is_fictional=settings.persona_catalog == 'fictional'
  )
  participants = await repository.list_participants_for([p.id for p in parties])
  return [PartyOut.of(p) for p in participants]
