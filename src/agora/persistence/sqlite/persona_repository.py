"""SQLite implementation of the `PersonaRepository` port."""

import json
import sqlite3
from collections.abc import Sequence
from typing import Any

import aiosqlite

from agora.personas.errors import (
  PartyConflictError,
  PartyNotFoundError,
  SpokespersonConflictError,
)
from agora.personas.models import Participant, Party, Spokesperson

_PARTY_COLUMNS = (
  'id, name, acronym, description, is_fictional, color, catalog_order'
)
_SPOKESPERSON_COLUMNS = (
  'id, party_id, display_name, communication_style, rhetorical_traits, model'
)


class SqlitePersonaRepository:
  """Stores parties and spokespersons; one spokesperson per party."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def upsert_party(self, party: Party) -> None:
    try:
      await self._conn.execute(
        f'INSERT INTO parties ({_PARTY_COLUMNS})'
        ' VALUES (?, ?, ?, ?, ?, ?, ?)'
        ' ON CONFLICT (id) DO UPDATE SET name = excluded.name,'
        ' acronym = excluded.acronym, description = excluded.description,'
        ' is_fictional = excluded.is_fictional, color = excluded.color,'
        ' catalog_order = excluded.catalog_order',
        (
          party.id,
          party.name,
          party.acronym,
          party.description,
          int(party.is_fictional),
          party.color,
          party.catalog_order,
        ),
      )
    except sqlite3.IntegrityError as error:
      await self._conn.rollback()
      raise PartyConflictError(
        f'acronym {party.acronym} is already used by another party'
      ) from error
    await self._conn.commit()

  async def upsert_spokesperson(self, spokesperson: Spokesperson) -> None:
    current = await self.get_spokesperson_for_party(spokesperson.party_id)
    if current is not None and current.id != spokesperson.id:
      raise SpokespersonConflictError(
        f'party {spokesperson.party_id} already has spokesperson {current.id}'
      )
    try:
      await self._conn.execute(
        f'INSERT INTO spokespersons ({_SPOKESPERSON_COLUMNS})'
        ' VALUES (?, ?, ?, ?, ?, ?)'
        ' ON CONFLICT (id) DO UPDATE SET party_id = excluded.party_id,'
        ' display_name = excluded.display_name,'
        ' communication_style = excluded.communication_style,'
        ' rhetorical_traits = excluded.rhetorical_traits,'
        ' model = excluded.model',
        (
          spokesperson.id,
          spokesperson.party_id,
          spokesperson.display_name,
          spokesperson.communication_style,
          json.dumps(list(spokesperson.rhetorical_traits)),
          spokesperson.model,
        ),
      )
    except sqlite3.IntegrityError as error:
      await self._conn.rollback()
      if error.sqlite_errorname == 'SQLITE_CONSTRAINT_FOREIGNKEY':
        raise PartyNotFoundError(spokesperson.party_id) from error
      raise SpokespersonConflictError(
        f'party {spokesperson.party_id} already has a spokesperson'
      ) from error
    await self._conn.commit()

  async def list_parties(
    self, *, is_fictional: bool | None = None
  ) -> list[Party]:
    where, params = '', tuple[int, ...]()
    if is_fictional is not None:
      where, params = ' WHERE is_fictional = ?', (int(is_fictional),)
    async with self._conn.execute(
      f'SELECT {_PARTY_COLUMNS} FROM parties{where}'
      ' ORDER BY catalog_order, name, id',
      params,
    ) as cursor:
      rows = await cursor.fetchall()
    return [_to_party(row) for row in rows]

  async def get_party(self, party_id: str) -> Party | None:
    async with self._conn.execute(
      f'SELECT {_PARTY_COLUMNS} FROM parties WHERE id = ?', (party_id,)
    ) as cursor:
      row = await cursor.fetchone()
    return None if row is None else _to_party(row)

  async def get_spokesperson_for_party(
    self, party_id: str
  ) -> Spokesperson | None:
    async with self._conn.execute(
      f'SELECT {_SPOKESPERSON_COLUMNS} FROM spokespersons WHERE party_id = ?',
      (party_id,),
    ) as cursor:
      row = await cursor.fetchone()
    return None if row is None else _to_spokesperson(row)

  async def list_participants_for(
    self, party_ids: Sequence[str]
  ) -> list[Participant]:
    participants: list[Participant] = []
    for party_id in party_ids:
      party = await self.get_party(party_id)
      spokesperson = await self.get_spokesperson_for_party(party_id)
      if party is None or spokesperson is None:
        raise PartyNotFoundError(party_id)
      participants.append(Participant(party=party, spokesperson=spokesperson))
    return participants


def _to_party(row: sqlite3.Row | tuple[Any, ...]) -> Party:
  return Party(
    id=row[0],
    name=row[1],
    acronym=row[2],
    description=row[3],
    is_fictional=bool(row[4]),
    color=row[5],
    catalog_order=row[6],
  )


def _to_spokesperson(row: sqlite3.Row | tuple[Any, ...]) -> Spokesperson:
  return Spokesperson(
    id=row[0],
    party_id=row[1],
    display_name=row[2],
    communication_style=row[3],
    rhetorical_traits=tuple(json.loads(row[4])),
    model=row[5],
  )
