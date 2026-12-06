"""SQLite implementation of the `ChallengeRepository` port (`challenges`,
migration 20).

Every write is no-commit: `insert` and `resolve` run inside the
transaction of the turn the challenge comes from or that resolves it,
`expire` inside the round start's, `drop_pending` inside the topic
change's, `drop` inside the repetition check's (after the turn), and
`expire_on_terminal` inside the debate's terminal status change
(`stopped`, `finished` or `failed`; see
`SqliteDebateRepository.update_status`). Writes return the rows they
changed, read by the same statement (`RETURNING`).
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import aiosqlite

from agora.debate.challenges import (
  EXPIRED_REASON,
  TERMINAL_REASONS,
  Challenge,
  ChallengeKind,
  ChallengeStatus,
)
from agora.debate.models import DebateStatus
from agora.shared.types import utc_now

# Reason of the challenges still pending when their debate finishes
# (kept for callers of the earlier name).
FINISHED_REASON = TERMINAL_REASONS[DebateStatus.FINISHED]

_COLUMNS = (
  'id, debate_id, source_intervention_id, source_agent_id,'
  ' target_agent_id, target_intervention_id, kind, status, round_number,'
  ' resolved_by_intervention_id, resolved_round, reason, created_at,'
  ' resolved_at'
)


async def expire_on_terminal(
  conn: aiosqlite.Connection, debate_id: str, status: DebateStatus
) -> list[Challenge]:
  """Expire, without committing, the debate's pending challenges when
  `status` is terminal (reason from `TERMINAL_REASONS`, resolved in the
  debate's last round); none otherwise. Only `pending` rows move, so
  running it again changes nothing."""
  reason = TERMINAL_REASONS.get(status)
  if reason is None:
    return []
  async with conn.execute(
    'UPDATE challenges SET status = ?, reason = ?, resolved_at = ?,'
    ' resolved_round = (SELECT MAX(number) FROM rounds WHERE debate_id = ?)'
    " WHERE debate_id = ? AND status = 'pending'"
    f' RETURNING {_COLUMNS}',
    (
      ChallengeStatus.EXPIRED.value,
      reason,
      utc_now().isoformat(),
      debate_id,
      debate_id,
    ),
  ) as cursor:
    rows = await cursor.fetchall()
  return sorted(map(_challenge, rows), key=lambda c: c.id or 0)


class SqliteChallengeRepository:
  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def insert(self, challenge: Challenge) -> Challenge:
    cursor = await self._conn.execute(
      'INSERT INTO challenges (debate_id, source_intervention_id,'
      ' source_agent_id, target_agent_id, target_intervention_id, kind,'
      ' status, round_number, resolved_by_intervention_id, resolved_round,'
      ' reason, created_at, resolved_at)'
      ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
      (
        challenge.debate_id,
        challenge.source_intervention_id,
        challenge.source_agent_id,
        challenge.target_agent_id,
        challenge.target_intervention_id,
        challenge.kind,
        challenge.status.value,
        challenge.round_number,
        challenge.resolved_by_intervention_id,
        challenge.resolved_round,
        challenge.reason,
        challenge.created_at.isoformat(),
        None
        if challenge.resolved_at is None
        else challenge.resolved_at.isoformat(),
      ),
    )
    return challenge.model_copy(update={'id': cursor.lastrowid})

  async def resolve(
    self,
    ids: Sequence[int],
    intervention_id: str,
    *,
    debate_id: str,
    round_number: int,
  ) -> list[Challenge]:
    if not ids:
      return []
    placeholders = ', '.join('?' for _ in ids)
    return await self._update(
      'SET status = ?, resolved_by_intervention_id = ?, resolved_round = ?,'
      ' resolved_at = ?'
      f" WHERE debate_id = ? AND status = 'pending' AND id IN ({placeholders})",
      (
        ChallengeStatus.ANSWERED.value,
        intervention_id,
        round_number,
        utc_now().isoformat(),
        debate_id,
        *ids,
      ),
    )

  async def expire(
    self, debate_id: str, *, created_before_round: int, round_number: int
  ) -> list[Challenge]:
    return await self._update(
      'SET status = ?, reason = ?, resolved_round = ?, resolved_at = ?'
      " WHERE debate_id = ? AND status = 'pending' AND round_number < ?",
      (
        ChallengeStatus.EXPIRED.value,
        EXPIRED_REASON,
        round_number,
        utc_now().isoformat(),
        debate_id,
        created_before_round,
      ),
    )

  async def drop_pending(
    self, debate_id: str, *, reason: str, round_number: int | None
  ) -> list[Challenge]:
    return await self._update(
      'SET status = ?, reason = ?, resolved_round = ?, resolved_at = ?'
      " WHERE debate_id = ? AND status = 'pending'",
      (
        ChallengeStatus.DROPPED.value,
        reason,
        round_number,
        utc_now().isoformat(),
        debate_id,
      ),
    )

  async def drop(
    self,
    ids: Sequence[int],
    *,
    debate_id: str,
    reason: str,
    round_number: int,
  ) -> list[Challenge]:
    if not ids:
      return []
    placeholders = ', '.join('?' for _ in ids)
    return await self._update(
      'SET status = ?, reason = ?, resolved_round = ?, resolved_at = ?'
      f" WHERE debate_id = ? AND status = 'pending' AND id IN ({placeholders})",
      (
        ChallengeStatus.DROPPED.value,
        reason,
        round_number,
        utc_now().isoformat(),
        debate_id,
        *ids,
      ),
    )

  async def list_for_debate(self, debate_id: str) -> list[Challenge]:
    """Every challenge of the debate, oldest first."""
    return await self._select('WHERE debate_id = ? ORDER BY id', (debate_id,))

  async def pending(self, debate_id: str) -> list[Challenge]:
    """The debate's pending challenges, oldest first."""
    return await self._select(
      "WHERE debate_id = ? AND status = 'pending' ORDER BY id", (debate_id,)
    )

  async def _update(
    self, statement: str, params: Sequence[Any]
  ) -> list[Challenge]:
    async with self._conn.execute(
      f'UPDATE challenges {statement} RETURNING {_COLUMNS}', params
    ) as cursor:
      rows = await cursor.fetchall()
    return sorted(map(_challenge, rows), key=lambda c: c.id or 0)

  async def _select(self, where: str, params: Sequence[Any]) -> list[Challenge]:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM challenges {where}', params
    ) as cursor:
      rows = await cursor.fetchall()
    return [_challenge(row) for row in rows]


def _kind(value: str) -> ChallengeKind:
  if value == 'question':
    return 'question'
  if value == 'clarification':
    return 'clarification'
  if value == 'reply_request':
    return 'reply_request'
  return 'challenge'


def _challenge(row: Sequence[Any]) -> Challenge:
  return Challenge(
    id=row[0],
    debate_id=row[1],
    source_intervention_id=row[2],
    source_agent_id=row[3],
    target_agent_id=row[4],
    target_intervention_id=row[5],
    kind=_kind(row[6]),
    status=ChallengeStatus(row[7]),
    round_number=row[8],
    resolved_by_intervention_id=row[9],
    resolved_round=row[10],
    reason=row[11],
    created_at=datetime.fromisoformat(row[12]),
    resolved_at=None if row[13] is None else datetime.fromisoformat(row[13]),
  )
