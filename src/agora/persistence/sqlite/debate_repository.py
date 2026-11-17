"""SQLite implementation of the `DebateRepository` port."""

import json
import sqlite3
from datetime import datetime
from typing import Any

import aiosqlite
from pydantic import TypeAdapter

from agora.debate.errors import DebateNotFoundError, DuplicateInterventionError
from agora.debate.models import (
  Debate,
  DebateConfig,
  DebateStatus,
  Intervention,
  InterventionKind,
)
from agora.knowledge.models import Citation

_CITATIONS = TypeAdapter(tuple[Citation, ...])

_INTERVENTION_COLUMNS = (
  'id, debate_id, round_number, sequence, speaker_id, kind, content, '
  'addressed_to, citations, created_at'
)


class SqliteDebateRepository:
  """Stores debates and interventions; JSON columns keep Decimal as text."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def add(self, debate: Debate) -> None:
    await self._conn.execute(
      'INSERT INTO debates (id, topic, party_ids, config, status, created_at)'
      ' VALUES (?, ?, ?, ?, ?, ?)',
      (
        debate.id,
        debate.topic,
        json.dumps(list(debate.party_ids)),
        debate.config.model_dump_json(),
        debate.status.value,
        debate.created_at.isoformat(),
      ),
    )
    await self._conn.commit()

  async def get(self, debate_id: str) -> Debate | None:
    async with self._conn.execute(
      'SELECT id, topic, party_ids, config, status, created_at'
      ' FROM debates WHERE id = ?',
      (debate_id,),
    ) as cursor:
      row = await cursor.fetchone()
    if row is None:
      return None
    return Debate(
      id=row[0],
      topic=row[1],
      party_ids=tuple(json.loads(row[2])),
      config=DebateConfig.model_validate_json(row[3]),
      status=DebateStatus(row[4]),
      created_at=datetime.fromisoformat(row[5]),
    )

  async def update_status(self, debate_id: str, status: DebateStatus) -> None:
    cursor = await self._conn.execute(
      'UPDATE debates SET status = ? WHERE id = ?', (status.value, debate_id)
    )
    await self._conn.commit()
    if cursor.rowcount == 0:
      raise DebateNotFoundError(debate_id)

  async def append_intervention(self, intervention: Intervention) -> None:
    try:
      await self._conn.execute(
        f'INSERT INTO interventions ({_INTERVENTION_COLUMNS})'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
          intervention.id,
          intervention.debate_id,
          intervention.round_number,
          intervention.sequence,
          intervention.speaker_id,
          intervention.kind.value,
          intervention.content,
          json.dumps(list(intervention.addressed_to)),
          _CITATIONS.dump_json(intervention.citations).decode(),
          intervention.created_at.isoformat(),
        ),
      )
    except sqlite3.IntegrityError as error:
      await self._conn.rollback()
      if error.sqlite_errorname == 'SQLITE_CONSTRAINT_FOREIGNKEY':
        raise DebateNotFoundError(intervention.debate_id) from error
      raise DuplicateInterventionError(intervention.id) from error
    await self._conn.commit()

  async def list_interventions(
    self,
    debate_id: str,
    *,
    after_sequence: int | None = None,
    limit: int | None = None,
  ) -> list[Intervention]:
    query = f'SELECT {_INTERVENTION_COLUMNS} FROM interventions'
    query += ' WHERE debate_id = ?'
    params: list[Any] = [debate_id]
    if after_sequence is not None:
      query += ' AND sequence > ?'
      params.append(after_sequence)
    query += ' ORDER BY sequence'
    if limit is not None:
      query += ' LIMIT ?'
      params.append(limit)
    async with self._conn.execute(query, params) as cursor:
      rows = await cursor.fetchall()
    return [_to_intervention(row) for row in rows]


def _to_intervention(row: sqlite3.Row | tuple[Any, ...]) -> Intervention:
  return Intervention(
    id=row[0],
    debate_id=row[1],
    round_number=row[2],
    sequence=row[3],
    speaker_id=row[4],
    kind=InterventionKind(row[5]),
    content=row[6],
    addressed_to=tuple(json.loads(row[7])),
    citations=_CITATIONS.validate_json(row[8]),
    created_at=datetime.fromisoformat(row[9]),
  )
