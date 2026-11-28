"""Fixtures of the search tests."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from agora.debate.models import Debate
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.personas.seed import seed_personas
from tests.api.helpers import PARTY_IDS
from tests.search.support import Env


@pytest.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
  conn = await open_database(tmp_path / 'agora.db')
  await apply_migrations(conn)
  await seed_personas(SqlitePersonaRepository(conn))
  await SqliteDebateRepository(conn).add(
    Debate(id='d1', topic='Paro', party_ids=tuple(PARTY_IDS[:2]))
  )
  try:
    yield Env(conn)
  finally:
    await conn.close()
