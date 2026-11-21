"""SQLite implementation of the `RepetitionFlagRepository` port
(`repetition_flags`, migration 22).

`add` is no-commit: it runs inside the short transaction the graph opens
after the flagged turn was persisted (under the run's `write_lock`).
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import aiosqlite

from agora.debate.repetition import (
  REPETITION_KINDS,
  RepetitionFlag,
  RepetitionKind,
)

_FIELDS = (
  'debate_id, intervention_id, speaker_id, kind, ngram_score,'
  ' embedding_score, compared_intervention_id, counterpart_id,'
  ' challenge_id, after_topic_change, reason, created_at'
)
_COLUMNS = f'id, {_FIELDS}'


class SqliteRepetitionFlagRepository:
  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def add(self, flag: RepetitionFlag) -> RepetitionFlag:
    cursor = await self._conn.execute(
      f'INSERT INTO repetition_flags ({_FIELDS})'
      ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
      (
        flag.debate_id,
        flag.intervention_id,
        flag.speaker_id,
        flag.kind,
        flag.ngram_score,
        flag.embedding_score,
        flag.compared_intervention_id,
        flag.counterpart_id,
        flag.challenge_id,
        int(flag.after_topic_change),
        flag.reason,
        flag.created_at.isoformat(),
      ),
    )
    return flag.model_copy(update={'id': cursor.lastrowid})

  async def for_intervention(
    self, debate_id: str, intervention_id: str
  ) -> list[RepetitionFlag]:
    return await self._select(
      'WHERE debate_id = ? AND intervention_id = ? ORDER BY id',
      (debate_id, intervention_id),
    )

  async def list_for_debate(self, debate_id: str) -> list[RepetitionFlag]:
    return await self._select('WHERE debate_id = ? ORDER BY id', (debate_id,))

  async def _select(
    self, where: str, params: Sequence[Any]
  ) -> list[RepetitionFlag]:
    async with self._conn.execute(
      f'SELECT {_COLUMNS} FROM repetition_flags {where}', params
    ) as cursor:
      rows = await cursor.fetchall()
    return [_flag(row) for row in rows]


def _kind(value: str) -> RepetitionKind:
  for kind in REPETITION_KINDS:
    if kind == value:
      return kind
  raise ValueError(f'unknown repetition kind {value!r}')


def _flag(row: Sequence[Any]) -> RepetitionFlag:
  return RepetitionFlag(
    id=row[0],
    debate_id=row[1],
    intervention_id=row[2],
    speaker_id=row[3],
    kind=_kind(row[4]),
    ngram_score=row[5],
    embedding_score=row[6],
    compared_intervention_id=row[7],
    counterpart_id=row[8],
    challenge_id=row[9],
    after_topic_change=bool(row[10]),
    reason=row[11],
    created_at=datetime.fromisoformat(row[12]),
  )
