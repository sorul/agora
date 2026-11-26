"""Retrieval cache counters only count searches that reached the cache:
a failed or unconfigured retrieval never consulted it, so it must not
lower the reported hit rate (Phase 5 "low retrieval cache hit rate")."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agora.debate.models import Debate
from agora.observability.trace import TraceEvent
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.personas.seed import load_personas, seed_personas

PARTY_IDS = tuple(p.party.id for p in load_personas())[:2]


def retrieval(**payload: Any) -> TraceEvent:
  return TraceEvent(
    debate_id='d1', kind='retrieval', ts=datetime.now(UTC), payload=payload
  )


async def test_failed_retrievals_are_not_cache_lookups(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    await seed_personas(SqlitePersonaRepository(conn))
    await SqliteDebateRepository(conn).add(
      Debate(id='d1', topic='Tema', party_ids=PARTY_IDS)
    )
    traces = SqliteTraceRepository(conn)
    for event in (
      retrieval(cache_hit=True, error=None),
      retrieval(cache_hit=False, error=None),
      retrieval(cache_hit=False, error='not_configured'),
      retrieval(cache_hit=False, error='RuntimeError'),
    ):
      await traces.append(event)

    counters = await traces.cache_counters('d1')
  finally:
    await conn.close()

  assert counters.retrieval_searches == 2
  assert counters.retrieval_cache_hits == 1
