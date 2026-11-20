"""SQLite implementation of the `DebateRepository` port.

Citations: the `intervention_citations` table (migration 6) is canonical.
They are inserted in the same transaction as their intervention, and new
rows keep `'[]'` in the legacy `interventions.citations` JSON column.
Reading prefers the table and falls back to the legacy JSON only when the
table holds no row for that intervention (rows written before Phase 2).
"""

import json
import sqlite3
from datetime import datetime
from typing import Any

import aiosqlite
from pydantic import TypeAdapter

from agora.debate.errors import (
  DebateNotFoundError,
  DuplicateInterventionError,
  InvalidStatusTransitionError,
  UnknownPartyError,
)
from agora.debate.lifecycle import sources_of
from agora.debate.models import (
  Debate,
  DebateConfig,
  DebateStatus,
  EvidenceStatus,
  Intervention,
  InterventionKind,
  ModeratorMessageKind,
)
from agora.debate.questions import DirectedQuestion
from agora.knowledge.models import Citation
from agora.persistence.sqlite.challenge_repository import expire_on_finish
from agora.persistence.sqlite.question_repository import settle_pending

_CITATIONS = TypeAdapter(tuple[Citation, ...])

_INTERVENTION_COLUMNS = (
  'id, debate_id, round_number, sequence, speaker_id, kind, content, '
  'addressed_to, citations, created_at, truncated, event_seq, '
  'evidence_status, invalid_citation_markers, message_kind, '
  'refers_to_intervention_id'
)
_CITATION_COLUMNS = (
  'intervention_id, position, document_id, chunk_id, filename, page, '
  'section, excerpt'
)


class SqliteDebateRepository:
  """Stores debates and interventions; JSON columns keep Decimal as text.

  `add` stores the debate with whatever status it carries (new debates
  are `created`); every later change goes through `update_status`.
  """

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def add(self, debate: Debate) -> None:
    missing = await self._unknown_parties(debate.party_ids)
    if missing:
      raise UnknownPartyError(', '.join(missing))
    try:
      await self._conn.execute(
        'INSERT INTO debates'
        ' (id, topic, config, status, status_reason, created_at)'
        ' VALUES (?, ?, ?, ?, ?, ?)',
        (
          debate.id,
          debate.topic,
          debate.config.model_dump_json(),
          debate.status.value,
          debate.status_reason,
          debate.created_at.isoformat(),
        ),
      )
      await self._conn.executemany(
        'INSERT INTO debate_participants (debate_id, party_id, position)'
        ' VALUES (?, ?, ?)',
        [
          (debate.id, party_id, position)
          for position, party_id in enumerate(debate.party_ids)
        ],
      )
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()

  async def get(self, debate_id: str) -> Debate | None:
    async with self._conn.execute(
      'SELECT id, topic, config, status, status_reason, created_at'
      ' FROM debates WHERE id = ?',
      (debate_id,),
    ) as cursor:
      row = await cursor.fetchone()
    if row is None:
      return None
    async with self._conn.execute(
      'SELECT party_id FROM debate_participants'
      ' WHERE debate_id = ? ORDER BY position',
      (debate_id,),
    ) as cursor:
      party_ids = tuple(r[0] for r in await cursor.fetchall())
    return Debate(
      id=row[0],
      topic=row[1],
      party_ids=party_ids,
      config=DebateConfig.model_validate_json(row[2]),
      status=DebateStatus(row[3]),
      status_reason=row[4],
      created_at=datetime.fromisoformat(row[5]),
    )

  async def update_status(
    self,
    debate_id: str,
    status: DebateStatus,
    *,
    reason: str | None = None,
  ) -> list[DirectedQuestion]:
    # The guard and the write are one statement: no concurrent writer can
    # slip an incompatible status in between.
    sources = sorted(s.value for s in sources_of(status))
    placeholders = ', '.join('?' for _ in sources)
    cursor = await self._conn.execute(
      'UPDATE debates SET status = ?, status_reason = ?'
      f' WHERE id = ? AND status IN ({placeholders})',
      (status.value, reason, debate_id, *sources),
    )
    changed = cursor.rowcount > 0
    settled: list[DirectedQuestion] = []
    if changed:
      # A terminal status settles the pending directed questions in the
      # same commit (see `agora.debate.questions`); the rows it settled
      # are returned for the caller to announce. `finished` also expires
      # the pending challenges (`expire_on_finish`).
      try:
        settled = await settle_pending(self._conn, debate_id, status)
        await expire_on_finish(self._conn, debate_id, status)
      except BaseException:
        await self._conn.rollback()
        raise
    await self._conn.commit()
    if changed:
      return settled
    async with self._conn.execute(
      'SELECT status FROM debates WHERE id = ?', (debate_id,)
    ) as found:
      row = await found.fetchone()
    if row is None:
      raise DebateNotFoundError(debate_id)
    raise InvalidStatusTransitionError(debate_id, DebateStatus(row[0]), status)

  async def _unknown_parties(self, party_ids: tuple[str, ...]) -> list[str]:
    placeholders = ', '.join('?' for _ in party_ids)
    async with self._conn.execute(
      f'SELECT id FROM parties WHERE id IN ({placeholders})', party_ids
    ) as cursor:
      known = {row[0] for row in await cursor.fetchall()}
    return [party_id for party_id in party_ids if party_id not in known]

  async def append_intervention(self, intervention: Intervention) -> None:
    try:
      await self.insert_intervention(intervention)
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()

  async def insert_intervention(self, intervention: Intervention) -> None:
    """The intervention and its citations, without committing (inside a
    caller-owned transaction, which rolls back on error)."""
    try:
      await self._conn.execute(
        f'INSERT INTO interventions ({_INTERVENTION_COLUMNS})'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
          intervention.id,
          intervention.debate_id,
          intervention.round_number,
          intervention.sequence,
          intervention.speaker_id,
          intervention.kind.value,
          intervention.content,
          json.dumps(list(intervention.addressed_to)),
          '[]',
          intervention.created_at.isoformat(),
          int(intervention.truncated),
          intervention.event_seq,
          None
          if intervention.evidence_status is None
          else intervention.evidence_status.value,
          json.dumps(list(intervention.invalid_citation_markers)),
          None
          if intervention.message_kind is None
          else intervention.message_kind.value,
          intervention.refers_to_intervention_id,
        ),
      )
      await self._conn.executemany(
        f'INSERT INTO intervention_citations ({_CITATION_COLUMNS})'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [
          (
            intervention.id,
            position,
            c.document_id,
            c.chunk_id,
            c.filename,
            c.page,
            c.section,
            c.excerpt,
          )
          for position, c in enumerate(intervention.citations)
        ],
      )
    except sqlite3.IntegrityError as error:
      if error.sqlite_errorname == 'SQLITE_CONSTRAINT_FOREIGNKEY':
        raise DebateNotFoundError(intervention.debate_id) from error
      raise DuplicateInterventionError(intervention.id) from error

  async def set_intervention_event_seq(
    self, intervention_id: str, event_seq: int
  ) -> None:
    await self._conn.execute(
      'UPDATE interventions SET event_seq = ? WHERE id = ?',
      (event_seq, intervention_id),
    )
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
    citations = await self._citations_for([row[0] for row in rows])
    return [_to_intervention(row, citations.get(row[0])) for row in rows]

  async def _citations_for(
    self, intervention_ids: list[str]
  ) -> dict[str, tuple[Citation, ...]]:
    found: dict[str, list[Citation]] = {}
    # Stay well under SQLite's bound-parameter limit.
    for start in range(0, len(intervention_ids), 500):
      batch = intervention_ids[start : start + 500]
      placeholders = ', '.join('?' for _ in batch)
      async with self._conn.execute(
        f'SELECT {_CITATION_COLUMNS} FROM intervention_citations'
        f' WHERE intervention_id IN ({placeholders})'
        ' ORDER BY intervention_id, position',
        batch,
      ) as cursor:
        for row in await cursor.fetchall():
          found.setdefault(row[0], []).append(
            Citation(
              document_id=row[2],
              chunk_id=row[3],
              filename=row[4],
              page=row[5],
              section=row[6],
              excerpt=row[7],
            )
          )
    return {key: tuple(value) for key, value in found.items()}


def _to_intervention(
  row: sqlite3.Row | tuple[Any, ...],
  citations: tuple[Citation, ...] | None,
) -> Intervention:
  return Intervention(
    id=row[0],
    debate_id=row[1],
    round_number=row[2],
    sequence=row[3],
    speaker_id=row[4],
    kind=InterventionKind(row[5]),
    content=row[6],
    addressed_to=tuple(json.loads(row[7])),
    citations=(
      citations if citations is not None else _CITATIONS.validate_json(row[8])
    ),
    created_at=datetime.fromisoformat(row[9]),
    truncated=bool(row[10]),
    event_seq=row[11],
    evidence_status=None if row[12] is None else EvidenceStatus(row[12]),
    invalid_citation_markers=tuple(json.loads(row[13])),
    message_kind=None if row[14] is None else ModeratorMessageKind(row[14]),
    refers_to_intervention_id=row[15],
  )
