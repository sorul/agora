"""SQLite implementation of the `DebateRepository` port.

Citations: the `intervention_citations` table (migration 6) is canonical.
They are inserted in the same transaction as their intervention, and new
rows keep `'[]'` in the legacy `interventions.citations` JSON column.
Reading prefers the table and falls back to the legacy JSON only when the
table holds no row for that intervention (rows written before Phase 2).

External citations (web search debates, migration 28) live in
`intervention_external_citations`, one row per cited marker pointing at
the debate's stored external source; they are inserted in the same
transaction and read back joined with `external_sources`.
"""

import json
import sqlite3
from collections.abc import Collection
from datetime import date, datetime
from decimal import Decimal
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
  CitedSource,
  Debate,
  DebateConfig,
  DebateStatus,
  DebateSummary,
  EvidenceStatus,
  HistoryPage,
  HistoryQuery,
  HistorySort,
  Intervention,
  InterventionKind,
  ModeratorMessageKind,
  PartyName,
)
from agora.debate.questions import DirectedQuestion
from agora.knowledge.models import Citation
from agora.persistence.sqlite.challenge_repository import expire_on_terminal
from agora.persistence.sqlite.question_repository import settle_pending
from agora.search.models import ExternalCitation

_CITATIONS = TypeAdapter(tuple[Citation, ...])

_INTERVENTION_COLUMNS = (
  'id, debate_id, round_number, sequence, speaker_id, kind, content, '
  'addressed_to, citations, created_at, truncated, event_seq, '
  'evidence_status, invalid_citation_markers, message_kind, '
  'refers_to_intervention_id'
)
# Per-debate aggregates of the history listing, in SQL so a page costs a
# bounded number of queries. `cost_sort` is a float only for ordering:
# exact totals are summed as decimals in Python for the page.
_HISTORY_FROM = """
  FROM (
    SELECT d.id, d.title, d.topic, d.config, d.status, d.status_reason,
      d.created_at,
      (SELECT COUNT(*) FROM rounds r
        WHERE r.debate_id = d.id AND r.status = 'completed')
        AS completed_rounds,
      (SELECT COUNT(*) FROM interventions i
        WHERE i.debate_id = d.id
          AND i.kind NOT IN ('moderator', 'topic_change'))
        AS intervention_count,
      (SELECT COALESCE(SUM(CAST(c.cost_eur AS REAL)), 0)
        FROM cost_records c WHERE c.debate_id = d.id) AS cost_sort,
      (SELECT CASE WHEN COUNT(*) = 0 OR SUM(r.ended_at IS NULL) > 0
          THEN NULL
          ELSE CAST(round((MAX(julianday(r.ended_at))
            - MIN(julianday(r.started_at))) * 86400) AS INTEGER)
        END
        FROM rounds r WHERE r.debate_id = d.id) AS duration
    FROM debates d
  ) AS h
"""
_HISTORY_SORT = {
  HistorySort.CREATED_AT: 'h.created_at',
  HistorySort.DURATION: 'h.duration',
  HistorySort.COST: 'h.cost_sort',
}
_CITATION_COLUMNS = (
  'intervention_id, position, document_id, chunk_id, filename, page, '
  'section, excerpt, marker'
)
_SNAPSHOT_COLUMNS = (
  'source_title, effective_date, publication_date, document_version'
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
        ' (id, title, topic, config, status, status_reason, created_at)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?)',
        (
          debate.id,
          debate.title,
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
      'SELECT id, topic, config, status, status_reason, created_at, title'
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
      title=row[6],
    )

  async def rename(self, debate_id: str, title: str) -> Debate | None:
    cursor = await self._conn.execute(
      'UPDATE debates SET title = ? WHERE id = ?', (title, debate_id)
    )
    await self._conn.commit()
    if cursor.rowcount == 0:
      return None
    return await self.get(debate_id)

  async def delete(
    self, debate_id: str, *, statuses: Collection[DebateStatus]
  ) -> bool:
    # Every table owning debate rows cascades from `debates` (directly or
    # through interventions and claims), except the event sequence high
    # water, which has no foreign key. The status guard and the delete
    # are one statement, inside the same transaction.
    allowed = sorted(s.value for s in statuses)
    placeholders = ', '.join('?' for _ in allowed)
    try:
      cursor = await self._conn.execute(
        f'DELETE FROM debates WHERE id = ? AND status IN ({placeholders})',
        (debate_id, *allowed),
      )
      if cursor.rowcount == 0:
        await self._conn.rollback()
        return False
      await self._conn.execute(
        'DELETE FROM debate_event_sequences WHERE debate_id = ?',
        (debate_id,),
      )
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()
    return True

  async def list_history(self, query: HistoryQuery) -> HistoryPage:
    await self._conn.create_function(
      'agora_casefold', 1, _casefold, deterministic=True
    )
    where, params = _history_filter(query)
    async with self._conn.execute(
      f'SELECT COUNT(*) {_HISTORY_FROM} {where}', params
    ) as cursor:
      count = await cursor.fetchone()
    key = _HISTORY_SORT[query.sort]
    direction = 'DESC' if query.descending else 'ASC'
    async with self._conn.execute(
      'SELECT h.id, h.title, h.topic, h.config, h.status, h.status_reason,'
      ' h.created_at, h.completed_rounds, h.intervention_count, h.duration'
      f' {_HISTORY_FROM} {where}'
      f' ORDER BY ({key} IS NULL), {key} {direction},'
      ' h.created_at DESC, h.id LIMIT ? OFFSET ?',
      (*params, query.limit, query.offset),
    ) as cursor:
      rows = list(await cursor.fetchall())
    page_ids = [row[0] for row in rows]
    parties = await self._party_names(page_ids)
    costs = await self._cost_totals(page_ids)
    return HistoryPage(
      total=0 if count is None else int(count[0]),
      items=tuple(
        DebateSummary(
          id=row[0],
          title=row[1],
          topic=row[2],
          parties=tuple(parties.get(row[0], ())),
          created_at=datetime.fromisoformat(row[6]),
          status=DebateStatus(row[4]),
          status_reason=row[5],
          completed_rounds=row[7],
          intervention_count=row[8],
          total_cost_eur=costs.get(row[0], Decimal('0')),
          duration_seconds=row[9],
          model=DebateConfig.model_validate_json(row[3]).model,
        )
        for row in rows
      ),
    )

  async def _party_names(
    self, debate_ids: list[str]
  ) -> dict[str, list[PartyName]]:
    found: dict[str, list[PartyName]] = {}
    if not debate_ids:
      return found
    placeholders = ', '.join('?' for _ in debate_ids)
    async with self._conn.execute(
      'SELECT dp.debate_id, dp.party_id, p.name FROM debate_participants dp'
      ' LEFT JOIN parties p ON p.id = dp.party_id'
      f' WHERE dp.debate_id IN ({placeholders})'
      ' ORDER BY dp.debate_id, dp.position',
      debate_ids,
    ) as cursor:
      for debate_id, party_id, name in await cursor.fetchall():
        found.setdefault(debate_id, []).append(
          PartyName(id=party_id, name=name)
        )
    return found

  async def _cost_totals(self, debate_ids: list[str]) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    if not debate_ids:
      return totals
    placeholders = ', '.join('?' for _ in debate_ids)
    async with self._conn.execute(
      'SELECT debate_id, cost_eur FROM cost_records'
      f' WHERE debate_id IN ({placeholders})',
      debate_ids,
    ) as cursor:
      for debate_id, cost in await cursor.fetchall():
        totals[debate_id] = totals.get(debate_id, Decimal('0')) + Decimal(cost)
    return totals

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
      # are returned for the caller to announce. It also expires the
      # pending challenges (`expire_on_terminal`).
      try:
        settled = await settle_pending(self._conn, debate_id, status)
        await expire_on_terminal(self._conn, debate_id, status)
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
      # The cited document's metadata is snapshotted in the same statement
      # (migration 25): it outlives the document.
      await self._conn.executemany(
        f'INSERT INTO intervention_citations ({_CITATION_COLUMNS},'
        f' {_SNAPSHOT_COLUMNS}) SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?,'
        ' d.source_title, d.effective_date, d.publication_date,'
        ' d.document_version FROM (SELECT ? AS id) c'
        ' LEFT JOIN documents d ON d.id = c.id',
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
            c.marker,
            c.document_id,
          )
          for position, c in enumerate(intervention.citations)
        ],
      )
      await self._conn.executemany(
        'INSERT INTO intervention_external_citations (intervention_id,'
        ' position, marker, debate_id, source_id) VALUES (?, ?, ?, ?, ?)',
        [
          (
            intervention.id,
            position,
            c.marker,
            intervention.debate_id,
            c.source_id,
          )
          for position, c in enumerate(intervention.external_citations)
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
    ids = [row[0] for row in rows]
    citations = await self._citations_for(ids)
    external = await self._external_citations_for(ids)
    return [
      _to_intervention(row, citations.get(row[0]), external.get(row[0], ()))
      for row in rows
    ]

  async def cited_sources(self, debate_id: str) -> dict[str, CitedSource]:
    """Per cited document, the latest snapshot its citations in the
    debate hold (any field set), by document id."""
    found: dict[str, CitedSource] = {}
    async with self._conn.execute(
      'SELECT c.document_id, c.source_title, c.effective_date,'
      ' c.publication_date, c.document_version'
      ' FROM intervention_citations c'
      ' JOIN interventions i ON i.id = c.intervention_id'
      ' WHERE i.debate_id = ? ORDER BY i.sequence, c.position',
      (debate_id,),
    ) as cursor:
      for row in await cursor.fetchall():
        if all(value is None for value in row[1:]):
          continue
        found[row[0]] = CitedSource(
          document_id=row[0],
          source_title=row[1],
          effective_date=_date(row[2]),
          publication_date=_date(row[3]),
          document_version=row[4],
        )
    return found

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
              marker=row[8],
            )
          )
    return {key: tuple(value) for key, value in found.items()}

  async def _external_citations_for(
    self, intervention_ids: list[str]
  ) -> dict[str, tuple[ExternalCitation, ...]]:
    found: dict[str, list[ExternalCitation]] = {}
    for start in range(0, len(intervention_ids), 500):
      batch = intervention_ids[start : start + 500]
      placeholders = ', '.join('?' for _ in batch)
      async with self._conn.execute(
        'SELECT c.intervention_id, c.marker, s.source_id, s.url, s.title,'
        ' s.publisher, s.published_date, s.retrieved_at, s.excerpt,'
        ' s.source_kind FROM intervention_external_citations c'
        ' JOIN external_sources s'
        ' ON s.debate_id = c.debate_id AND s.source_id = c.source_id'
        f' WHERE c.intervention_id IN ({placeholders})'
        ' ORDER BY c.intervention_id, c.position',
        batch,
      ) as cursor:
        for row in await cursor.fetchall():
          found.setdefault(row[0], []).append(
            ExternalCitation(
              marker=row[1],
              source_id=row[2],
              url=row[3],
              title=row[4],
              publisher=row[5],
              published_date=_date(row[6]),
              retrieved_at=datetime.fromisoformat(row[7]),
              excerpt=row[8],
              source_kind=row[9],
            )
          )
    return {key: tuple(value) for key, value in found.items()}


def _date(value: str | None) -> date | None:
  return None if value is None else date.fromisoformat(value)


def _casefold(value: str | None) -> str | None:
  return None if value is None else value.casefold()


def _history_filter(query: HistoryQuery) -> tuple[str, list[Any]]:
  clauses: list[str] = []
  params: list[Any] = []
  if query.search:
    clauses.append(
      '(instr(agora_casefold(h.title), ?) > 0'
      ' OR instr(agora_casefold(h.topic), ?) > 0)'
    )
    needle = query.search.casefold()
    params += [needle, needle]
  for party_id in query.party_ids:
    clauses.append(
      'EXISTS (SELECT 1 FROM debate_participants p'
      ' WHERE p.debate_id = h.id AND p.party_id = ?)'
    )
    params.append(party_id)
  if query.statuses:
    clauses.append(f'h.status IN ({", ".join("?" for _ in query.statuses)})')
    params += [s.value for s in query.statuses]
  # `created_at` is stored as UTC ISO 8601; the filter compares its day
  # in the machine's local time, like `default_title`.
  if query.created_from is not None:
    clauses.append("date(h.created_at, 'localtime') >= ?")
    params.append(query.created_from.isoformat())
  if query.created_to is not None:
    clauses.append("date(h.created_at, 'localtime') <= ?")
    params.append(query.created_to.isoformat())
  where = f'WHERE {" AND ".join(clauses)}' if clauses else ''
  return where, params


def _to_intervention(
  row: sqlite3.Row | tuple[Any, ...],
  citations: tuple[Citation, ...] | None,
  external: tuple[ExternalCitation, ...] = (),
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
    external_citations=external,
    created_at=datetime.fromisoformat(row[9]),
    truncated=bool(row[10]),
    event_seq=row[11],
    evidence_status=None if row[12] is None else EvidenceStatus(row[12]),
    invalid_citation_markers=tuple(json.loads(row[13])),
    message_kind=None if row[14] is None else ModeratorMessageKind(row[14]),
    refers_to_intervention_id=row[15],
  )
