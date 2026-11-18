import aiosqlite

from agora.persistence.sqlite.persona_repository import (
  SqlitePersonaRepository,
)
from agora.personas.seed import active_party_ids, load_personas, seed_personas


def test_active_parties_are_the_catalog_parties_in_order() -> None:
  personas = load_personas()

  assert active_party_ids() == tuple(p.party.id for p in personas)
  assert len(set(active_party_ids())) == len(personas) == 7
  assert all(p.spokesperson.party_id == p.party.id for p in personas)
  assert all(p.spokesperson.rhetorical_traits for p in personas)


async def test_seeding_is_idempotent(conn: aiosqlite.Connection) -> None:
  repo = SqlitePersonaRepository(conn)

  first = await seed_personas(repo)
  second = await seed_personas(repo)

  parties = await repo.list_parties()
  assert first == second == 7
  assert [p.id for p in parties] == list(active_party_ids())
  for party in parties:
    assert await repo.get_spokesperson_for_party(party.id) is not None
