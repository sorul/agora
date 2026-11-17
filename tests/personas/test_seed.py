import re

import aiosqlite

from agora.persistence.sqlite.persona_repository import (
  SqlitePersonaRepository,
)
from agora.personas.seed import load_fictional_personas, seed_fictional_personas

REAL_PARTY_MARKERS = ('PSOE', 'PP', 'VOX', 'SUMAR', 'PODEMOS', 'ERC', 'PNV')


def test_fixtures_are_four_distinct_fictional_parties() -> None:
  personas = load_fictional_personas()

  parties = [p.party for p in personas]
  acronyms = [p.acronym for p in parties]
  assert len(personas) == 4
  assert len(set(acronyms)) == 4
  assert all(re.fullmatch(r'[A-Z]{2,5}', a) for a in acronyms)
  assert all(p.is_fictional for p in parties)
  assert all('ficti' in p.name.lower() for p in parties)
  assert all('ficti' in p.description.lower() for p in parties)
  assert not set(acronyms) & set(REAL_PARTY_MARKERS)
  styles = [p.spokesperson.communication_style for p in personas]
  assert len(set(styles)) == 4
  assert all(p.spokesperson.party_id == p.party.id for p in personas)
  assert all(p.spokesperson.rhetorical_traits for p in personas)


async def test_seeding_is_idempotent(conn: aiosqlite.Connection) -> None:
  repo = SqlitePersonaRepository(conn)

  first = await seed_fictional_personas(repo)
  second = await seed_fictional_personas(repo)

  parties = await repo.list_parties()
  assert first == second == 4
  assert len(parties) == 4
  for party in parties:
    assert await repo.get_spokesperson_for_party(party.id) is not None
