"""SQLite implementation of the `DirectedQuestionRepository` port
(`directed_questions`, migration 17).

`insert` and `answer` never commit: they run inside the transaction of
the moderator row or of the answering turn. `settle_pending` is the one
SQL rule for terminal outcomes, shared by `SqliteDebateRepository.
update_status` (same commit as the terminal status) and the startup
sweep `settle_terminal`.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import aiosqlite

from agora.debate.lifecycle import TERMINAL_STATUSES
from agora.debate.models import DebateStatus
from agora.debate.questions import (
  TERMINAL_OUTCOMES,
  DirectedQuestion,
  DirectedQuestionStatus,
)
from agora.shared.types import utc_now

_COLUMNS = (
  'id, debate_id, moderator_intervention_id, target_party, status,'
  ' response_intervention_id, reason, created_at, resolved_at'
)


async def settle_pending(
  conn: aiosqlite.Connection,
  debate_id: str,
  status: DebateStatus,
  *,
  at: datetime | None = None,
) -> list[DirectedQuestion]:
  """Give the debate's pending questions the outcome of the terminal
  `status`, without committing; the questions it settled, read by the
  same statement (none for a non-terminal status)."""
  outcome = TERMINAL_OUTCOMES.get(status)
  if outcome is None:
    return []
  question_status, reason = outcome
  async with conn.execute(
    'UPDATE directed_questions SET status = ?, reason = ?, resolved_at = ?'
    " WHERE debate_id = ? AND status = 'pending'"
    f' RETURNING {_COLUMNS}',
    (
      question_status.value,
      reason,
      (at or utc_now()).isoformat(),
      debate_id,
    ),
  ) as cursor:
    rows = await cursor.fetchall()
  return sorted(map(_question, rows), key=lambda q: q.id or 0)


class SqliteDirectedQuestionRepository:
  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def insert(self, question: DirectedQuestion) -> DirectedQuestion:
    """Store a new question (no commit); returns it with its `id`."""
    cursor = await self._conn.execute(
      'INSERT INTO directed_questions (debate_id, moderator_intervention_id,'
      ' target_party, status, response_intervention_id, reason, created_at,'
      ' resolved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
      (
        question.debate_id,
        question.moderator_intervention_id,
        question.target_party,
        question.status.value,
        question.response_intervention_id,
        question.reason,
        question.created_at.isoformat(),
        None
        if question.resolved_at is None
        else question.resolved_at.isoformat(),
      ),
    )
    return question.model_copy(update={'id': cursor.lastrowid})

  async def answer(
    self,
    question_id: int,
    response_intervention_id: str,
    *,
    debate_id: str,
    speaker: str,
  ) -> DirectedQuestion | None:
    """Mark the question answered by the given turn of `speaker` (no
    commit), only while it is pending, of `debate_id` and addressed to
    `speaker`; the updated question, or `None` when nothing matched
    (nothing else is ever marked)."""
    cursor = await self._conn.execute(
      'UPDATE directed_questions SET status = ?,'
      ' response_intervention_id = ?, resolved_at = ?'
      ' WHERE id = ? AND debate_id = ? AND target_party = ?'
      " AND status = 'pending'",
      (
        DirectedQuestionStatus.ANSWERED.value,
        response_intervention_id,
        utc_now().isoformat(),
        question_id,
        debate_id,
        speaker,
      ),
    )
    if cursor.rowcount == 0:
      return None
    found = await self._select('WHERE id = ?', (question_id,))
    return found[0] if found else None

  async def list_for_debate(self, debate_id: str) -> list[DirectedQuestion]:
    """Every question of the debate, oldest first."""
    return await self._select('WHERE debate_id = ? ORDER BY id', (debate_id,))

  async def pending(self, debate_id: str) -> list[DirectedQuestion]:
    """The debate's pending questions, oldest first."""
    return await self._select(
      "WHERE debate_id = ? AND status = 'pending' ORDER BY id", (debate_id,)
    )

  async def get_many(self, ids: Sequence[int]) -> list[DirectedQuestion]:
    if not ids:
      return []
    placeholders = ', '.join('?' for _ in ids)
    return await self._select(
      f'WHERE id IN ({placeholders}) ORDER BY id', tuple(ids)
    )

  async def settle_terminal(self) -> list[DirectedQuestion]:
    """Settle, in one committed transaction, every pending question of
    a terminal debate (see `settle_pending`); the settled questions.
    Running it again changes nothing."""
    terminal = sorted(s.value for s in TERMINAL_STATUSES)
    placeholders = ', '.join('?' for _ in terminal)
    async with self._conn.execute(
      'SELECT q.id, d.id, d.status FROM directed_questions q'
      ' JOIN debates d ON d.id = q.debate_id'
      f" WHERE q.status = 'pending' AND d.status IN ({placeholders})",
      terminal,
    ) as cursor:
      rows = await cursor.fetchall()
    if not rows:
      return []
    statuses = {row[1]: DebateStatus(row[2]) for row in rows}
    settled: list[DirectedQuestion] = []
    try:
      for debate_id, status in statuses.items():
        settled += await settle_pending(self._conn, debate_id, status)
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()
    return sorted(settled, key=lambda q: q.id or 0)

  async def _select(
    self, where: str, params: Sequence[Any]
  ) -> list[DirectedQuestion]:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM directed_questions {where}', params
    ) as cursor:
      rows = await cursor.fetchall()
    return [_question(row) for row in rows]


def _question(row: Sequence[Any]) -> DirectedQuestion:
  return DirectedQuestion(
    id=row[0],
    debate_id=row[1],
    moderator_intervention_id=row[2],
    target_party=row[3],
    status=DirectedQuestionStatus(row[4]),
    response_intervention_id=row[5],
    reason=row[6],
    created_at=datetime.fromisoformat(row[7]),
    resolved_at=None if row[8] is None else datetime.fromisoformat(row[8]),
  )
