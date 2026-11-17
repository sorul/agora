"""Liveness endpoint that also checks the application database."""

from typing import Annotated

import aiosqlite
from fastapi import APIRouter, Depends

from agora.api.dependencies import get_database

router = APIRouter(prefix='/api', tags=['health'])


@router.get('/health')
async def health(
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
) -> dict[str, str]:
  async with database.execute('SELECT 1') as cursor:
    await cursor.fetchone()
  return {'status': 'ok'}
