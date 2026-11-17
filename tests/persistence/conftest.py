from collections.abc import AsyncIterator
from pathlib import Path

import aiosqlite
import pytest

from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.persona_repository import (
  SqlitePersonaRepository,
)
from agora.personas.models import Party, Spokesperson


@pytest.fixture
async def conn(tmp_path: Path) -> AsyncIterator[aiosqlite.Connection]:
  connection = await open_database(tmp_path / 'agora.db')
  await apply_migrations(connection)
  try:
    yield connection
  finally:
    await connection.close()


def make_party(party_id: str, acronym: str) -> Party:
  return Party(
    id=party_id,
    name=f'Partido Ficticio {acronym}',
    acronym=acronym,
    description='Datos de prueba ficticios.',
  )


def make_spokesperson(party_id: str, **overrides: object) -> Spokesperson:
  data: dict[str, object] = {
    'id': f'sp-{party_id}',
    'party_id': party_id,
    'display_name': f'Portavoz ficticio {party_id}',
    'communication_style': 'Sereno',
    'rhetorical_traits': ('datos', 'preguntas'),
  }
  data.update(overrides)
  return Spokesperson.model_validate(data)


async def seed_parties(
  conn: aiosqlite.Connection, *ids_and_acronyms: tuple[str, str]
) -> None:
  personas = SqlitePersonaRepository(conn)
  for party_id, acronym in ids_and_acronyms:
    await personas.upsert_party(make_party(party_id, acronym))
    await personas.upsert_spokesperson(make_spokesperson(party_id))


DEFAULT_PARTIES = (('pfn', 'PFN'), ('ufs', 'UFS'), ('mfc', 'MFC'))
