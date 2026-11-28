"""Read-only usage and cost analytics (see `agora.analytics`).

Computed from persisted records on every request: no LLM call, no write.
"""

from typing import Annotated

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, status

from agora.analytics.service import debate_analytics, global_analytics
from agora.api.analytics_schemas import DebateAnalyticsOut, GlobalAnalyticsOut
from agora.api.dependencies import get_database
from agora.debate.errors import DebateNotFoundError
from agora.persistence.sqlite.analytics_repository import (
  SqliteAnalyticsRepository,
)

router = APIRouter(prefix='/api', tags=['analytics'])


@router.get('/analytics')
async def get_global_analytics(
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
) -> GlobalAnalyticsOut:
  """Spend, tokens and calls over every debate, cost by provider and
  model and by role, and per-debate averages over completed debates."""
  reader = SqliteAnalyticsRepository(database)
  return GlobalAnalyticsOut.of(await global_analytics(reader))


@router.get('/debates/{debate_id}/analytics')
async def get_debate_analytics(
  debate_id: str,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
) -> DebateAnalyticsOut:
  """One debate's cost by party, role and round, accounting, latency,
  and retrieval, verification and coordination metrics."""
  reader = SqliteAnalyticsRepository(database)
  try:
    data = await debate_analytics(reader, debate_id)
  except DebateNotFoundError:
    raise HTTPException(
      status.HTTP_404_NOT_FOUND, 'Debate no encontrado.'
    ) from None
  return DebateAnalyticsOut.of(data)
