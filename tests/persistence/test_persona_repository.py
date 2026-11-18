from pathlib import Path

import aiosqlite
import pytest

from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.persona_repository import (
  SqlitePersonaRepository,
)
from agora.personas.errors import (
  PartyConflictError,
  PartyNotFoundError,
  SpokespersonConflictError,
)
from agora.personas.ports import PersonaRepository
from tests.persistence.conftest import make_party, make_spokesperson


@pytest.fixture
def personas(conn: aiosqlite.Connection) -> SqlitePersonaRepository:
  return SqlitePersonaRepository(conn)


def test_implements_port(personas: SqlitePersonaRepository) -> None:
  port: PersonaRepository = personas

  assert port is personas


async def test_upsert_and_read_party_and_spokesperson(
  personas: SqlitePersonaRepository,
) -> None:
  party = make_party('pfn', 'PFN')
  spokesperson = make_spokesperson('pfn', model='fake/other')

  await personas.upsert_party(party)
  await personas.upsert_spokesperson(spokesperson)

  assert await personas.get_party('pfn') == party
  assert await personas.get_party('missing') is None
  assert await personas.get_spokesperson_for_party('pfn') == spokesperson
  assert await personas.get_spokesperson_for_party('missing') is None


async def test_upsert_updates_existing_rows(
  personas: SqlitePersonaRepository,
) -> None:
  await personas.upsert_party(make_party('pfn', 'PFN'))
  await personas.upsert_spokesperson(make_spokesperson('pfn'))

  renamed = make_party('pfn', 'PFN').model_copy(update={'name': 'Nuevo'})
  restyled = make_spokesperson('pfn', communication_style='Irónico')
  await personas.upsert_party(renamed)
  await personas.upsert_spokesperson(restyled)

  assert await personas.list_parties() == [renamed]
  assert await personas.get_spokesperson_for_party('pfn') == restyled


async def test_one_spokesperson_per_party(
  personas: SqlitePersonaRepository,
) -> None:
  await personas.upsert_party(make_party('pfn', 'PFN'))
  await personas.upsert_spokesperson(make_spokesperson('pfn'))

  with pytest.raises(SpokespersonConflictError, match='pfn'):
    await personas.upsert_spokesperson(make_spokesperson('pfn', id='sp-other'))

  stored = await personas.get_spokesperson_for_party('pfn')
  assert stored is not None
  assert stored.id == 'sp-pfn'


async def test_spokesperson_requires_existing_party(
  personas: SqlitePersonaRepository,
) -> None:
  with pytest.raises(PartyNotFoundError):
    await personas.upsert_spokesperson(make_spokesperson('ghost'))


async def test_acronym_is_unique_across_parties(
  personas: SqlitePersonaRepository,
) -> None:
  await personas.upsert_party(make_party('pfn', 'PFN'))

  with pytest.raises(PartyConflictError, match='PFN'):
    await personas.upsert_party(make_party('other', 'PFN'))


async def test_list_participants_for_selected_parties_in_order(
  personas: SqlitePersonaRepository,
) -> None:
  for party_id, acronym in (('pfn', 'PFN'), ('ufs', 'UFS'), ('mfc', 'MFC')):
    await personas.upsert_party(make_party(party_id, acronym))
    await personas.upsert_spokesperson(make_spokesperson(party_id))

  participants = await personas.list_participants_for(('ufs', 'pfn'))

  assert [p.party.id for p in participants] == ['ufs', 'pfn']
  assert [p.spokesperson.party_id for p in participants] == ['ufs', 'pfn']


async def test_list_participants_rejects_unknown_or_unstaffed_party(
  personas: SqlitePersonaRepository,
) -> None:
  await personas.upsert_party(make_party('pfn', 'PFN'))
  await personas.upsert_spokesperson(make_spokesperson('pfn'))
  await personas.upsert_party(make_party('ufs', 'UFS'))

  with pytest.raises(PartyNotFoundError, match='ghost'):
    await personas.list_participants_for(('pfn', 'ghost'))
  with pytest.raises(PartyNotFoundError, match='ufs'):
    await personas.list_participants_for(('pfn', 'ufs'))


async def test_identities_persist_across_reopen(tmp_path: Path) -> None:
  path = tmp_path / 'agora.db'
  first = await open_database(path)
  await apply_migrations(first)
  await SqlitePersonaRepository(first).upsert_party(make_party('pfn', 'PFN'))
  await SqlitePersonaRepository(first).upsert_spokesperson(
    make_spokesperson('pfn')
  )
  await first.close()

  second = await open_database(path)
  try:
    await apply_migrations(second)
    personas = SqlitePersonaRepository(second)
    party = await personas.get_party('pfn')
    spokesperson = await personas.get_spokesperson_for_party('pfn')
  finally:
    await second.close()

  assert party == make_party('pfn', 'PFN')
  assert spokesperson == make_spokesperson('pfn')


async def test_color_and_order_persist_across_reopen(tmp_path: Path) -> None:
  path = tmp_path / 'agora.db'
  conn = await open_database(path)
  await apply_migrations(conn)
  colored = make_party('pfn', 'PFN').model_copy(
    update={'color': '#E30613', 'catalog_order': 1}
  )
  first = make_party('ufs', 'UFS').model_copy(update={'catalog_order': 0})
  await SqlitePersonaRepository(conn).upsert_party(colored)
  await SqlitePersonaRepository(conn).upsert_party(first)
  await conn.close()

  reopened = await open_database(path)
  try:
    await apply_migrations(reopened)
    repo = SqlitePersonaRepository(reopened)
    assert await repo.get_party('pfn') == colored
    assert [p.id for p in await repo.list_parties()] == ['ufs', 'pfn']
    recolored = colored.model_copy(update={'color': '#0056A6', 'name': 'X'})
    await repo.upsert_party(recolored)
    assert await repo.get_party('pfn') == recolored
    assert (await repo.get_party('ufs')) == first
    assert first.color is None
  finally:
    await reopened.close()


async def test_list_parties_filters_by_catalog(
  personas: SqlitePersonaRepository,
) -> None:
  real = make_party('psoe', 'PSOE').model_copy(update={'is_fictional': False})
  await personas.upsert_party(make_party('pfn', 'PFN'))
  await personas.upsert_party(real)

  assert await personas.list_parties(is_fictional=False) == [real]
  assert [p.id for p in await personas.list_parties(is_fictional=True)] == [
    'pfn'
  ]
  assert len(await personas.list_parties()) == 2
