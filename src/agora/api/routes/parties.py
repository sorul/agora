"""Catalog of parties with their fictional spokesperson."""

from typing import Annotated

import aiosqlite
from fastapi import APIRouter, Depends

from agora.api.dependencies import get_database
from agora.api.schemas import PartyOut
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository

router = APIRouter(prefix='/api', tags=['parties'])


@router.get('/parties')
async def list_parties(
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
) -> list[PartyOut]:
  repository = SqlitePersonaRepository(database)
  parties = await repository.list_parties()
  participants = await repository.list_participants_for([p.id for p in parties])
  return [PartyOut.of(p) for p in participants]
