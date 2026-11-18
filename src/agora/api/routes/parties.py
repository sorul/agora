"""Parties of the catalog with their simulated spokesperson."""

from typing import Annotated

import aiosqlite
from fastapi import APIRouter, Depends

from agora.api.dependencies import get_database
from agora.api.schemas import PartyOut
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.personas.seed import active_party_ids

router = APIRouter(prefix='/api', tags=['parties'])


@router.get('/parties')
async def list_parties(
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
) -> list[PartyOut]:
  """Only catalog parties, in catalog order; legacy parties stay stored
  for historical debates but are not offered."""
  participants = await SqlitePersonaRepository(database).list_participants_for(
    active_party_ids()
  )
  return [PartyOut.of(p) for p in participants]
