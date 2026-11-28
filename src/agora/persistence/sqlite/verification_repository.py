"""SQLite implementation of the `VerificationRepository` port.

A round is saved in one transaction: its state row is upserted, its
previous claims (and, by cascade, their evidence) are deleted and the new
claims, verdict columns and evidence rows are inserted, so re-saving a
round is idempotent and a failure leaves the earlier state intact.
Attempts (`verification_attempts`) are written one row per attempt, so
retries never duplicate claims: only the successful attempt saves them.

Correction relationships (`apply_correction`, table
`intervention_corrections`) are written together with the resolution
they cause, one row per intervention and claim. `record_correction` does
the same without committing, inside a caller-owned transaction (see
`persistence.sqlite.transaction`).

Claim resolutions (`resolve_claim`) only move forward (`open` →
`acknowledged` → `corrected`). Retries only ever save rounds that are not
`completed` (those have no claims yet), and a re-saved claim keeps its
stored resolution while it stays contradicted, so a resolution is never
lost. Claim references (`V-…`) are assigned over the whole debate in
storage order (see `assign_claim_refs`).

Verdict `flags` are stored as a JSON array (`'[]'` for claims and cache
entries stored before they existed), and each evidence row keeps the
document's `publication_date` / `document_version` as they were when the
claim was verified (NULL for older rows): later metadata edits never
rewrite a stored verdict.

External evidence of a web search debate's verdicts (migration 28) is
stored in `claim_external_evidence`, one row per marker pointing at the
debate's stored external source, saved and replaced with its claim.
"""

import json
import sqlite3
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import aiosqlite
from pydantic import TypeAdapter

from agora.debate.errors import DebateNotFoundError
from agora.shared.types import utc_now
from agora.verification.models import (
  RESOLUTION_RANK,
  CachedVerdict,
  Claim,
  ClaimKind,
  ClaimResolution,
  ClaimVerdict,
  EvidenceRef,
  EvidenceRelation,
  ExternalEvidenceRef,
  InterventionCorrection,
  RoundVerification,
  RoundVerificationStatus,
  Uncertainty,
  VerdictFlag,
  VerificationAttempt,
  VerificationStatus,
  VerifiedClaim,
  assign_claim_refs,
)

_EVIDENCE = TypeAdapter(tuple[EvidenceRef, ...])

_ROUND_COLUMNS = (
  'debate_id, round_number, status, model, error, claim_count, cost_eur, '
  'started_at, completed_at, attempt'
)
_ATTEMPT_COLUMNS = (
  'debate_id, round_number, attempt, status, error, cost_eur, started_at, '
  'completed_at'
)
_CLAIM_COLUMNS = (
  'id, debate_id, round_number, position, intervention_id, speaker_id, '
  'party_id, target_party_id, kind, quote, text, status, explanation, '
  'uncertainty, model, cache_key, from_cache, verified_at, resolution, '
  'resolved_by_intervention_id, resolved_at, flags'
)
_FEEDBACK_STATUSES = (
  VerificationStatus.CONTRADICTED.value,
  VerificationStatus.INSUFFICIENT_EVIDENCE.value,
)
_EVIDENCE_COLUMNS = (
  'claim_id, position, marker, document_id, chunk_id, filename, party_id, '
  'excerpt, relation, publication_date, document_version'
)


class SqliteVerificationRepository:
  """Stores fact-check rounds, claims, verdicts, evidence and the cache."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  async def upsert_round(self, verification: RoundVerification) -> None:
    try:
      await self._upsert_round(verification)
    except sqlite3.IntegrityError as error:
      await self._conn.rollback()
      raise DebateNotFoundError(verification.debate_id) from error
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()

  async def save_round(
    self,
    verification: RoundVerification,
    claims: Sequence[Claim],
    verdicts: Sequence[ClaimVerdict],
  ) -> None:
    _check_round(verification, claims, verdicts)
    by_claim = {v.claim_id: v for v in verdicts}
    try:
      kept = await self._resolutions(
        verification.debate_id, verification.round_number
      )
      await self._upsert_round(verification)
      await self._conn.execute(
        'DELETE FROM claims WHERE debate_id = ? AND round_number = ?',
        (verification.debate_id, verification.round_number),
      )
      await self._conn.executemany(
        f'INSERT INTO claims ({_CLAIM_COLUMNS}) VALUES ('
        + ', '.join('?' for _ in range(22))
        + ')',
        [
          _claim_row(position, claim, by_claim.get(claim.id), kept)
          for position, claim in enumerate(claims)
        ],
      )
      await self._conn.executemany(
        f'INSERT INTO claim_evidence ({_EVIDENCE_COLUMNS})'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [
          (
            verdict.claim_id,
            position,
            e.marker,
            e.document_id,
            e.chunk_id,
            e.filename,
            e.party_id,
            e.excerpt,
            e.relation.value,
            None
            if e.publication_date is None
            else e.publication_date.isoformat(),
            e.document_version,
          )
          for verdict in verdicts
          for position, e in enumerate(verdict.evidence)
        ],
      )
      await self._conn.executemany(
        'INSERT INTO claim_external_evidence (claim_id, position, marker,'
        ' debate_id, source_id, relation) VALUES (?, ?, ?, ?, ?, ?)',
        [
          (
            verdict.claim_id,
            position,
            e.marker,
            verification.debate_id,
            e.source_id,
            e.relation.value,
          )
          for verdict in verdicts
          for position, e in enumerate(verdict.external_evidence)
        ],
      )
    except sqlite3.IntegrityError as error:
      await self._conn.rollback()
      if error.sqlite_errorname == 'SQLITE_CONSTRAINT_FOREIGNKEY':
        raise DebateNotFoundError(verification.debate_id) from error
      raise
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()

  async def get_round(
    self, debate_id: str, round_number: int
  ) -> RoundVerification | None:
    async with self._conn.execute(
      f'SELECT {_ROUND_COLUMNS} FROM round_verifications'
      ' WHERE debate_id = ? AND round_number = ?',
      (debate_id, round_number),
    ) as cursor:
      row = await cursor.fetchone()
    return None if row is None else _to_round(row)

  async def list_rounds(self, debate_id: str) -> list[RoundVerification]:
    async with self._conn.execute(
      f'SELECT {_ROUND_COLUMNS} FROM round_verifications'
      ' WHERE debate_id = ? ORDER BY round_number',
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    return [_to_round(row) for row in rows]

  async def list_claims(
    self, debate_id: str, *, round_number: int | None = None
  ) -> list[VerifiedClaim]:
    query = f'SELECT {_CLAIM_COLUMNS} FROM claims WHERE debate_id = ?'
    params: list[Any] = [debate_id]
    if round_number is not None:
      query += ' AND round_number = ?'
      params.append(round_number)
    query += ' ORDER BY round_number, position'
    async with self._conn.execute(query, params) as cursor:
      rows = list(await cursor.fetchall())
    return await self._verified(debate_id, rows)

  async def list_feedback_candidates(
    self, debate_id: str, *, before_round: int
  ) -> list[VerifiedClaim]:
    """`contradicted` and `insufficient_evidence` claims of the rounds
    before `before_round` whose verification is `completed`, ordered by
    round, then extraction order. Failed, skipped, paused, cancelled and
    not-applicable rounds never contribute."""
    columns = ', '.join(f'c.{c.strip()}' for c in _CLAIM_COLUMNS.split(','))
    async with self._conn.execute(
      f'SELECT {columns} FROM claims c JOIN round_verifications r'
      ' ON r.debate_id = c.debate_id AND r.round_number = c.round_number'
      ' WHERE c.debate_id = ? AND c.round_number < ? AND r.status = ?'
      ' AND c.status IN (?, ?) ORDER BY c.round_number, c.position',
      (
        debate_id,
        before_round,
        RoundVerificationStatus.COMPLETED.value,
        *_FEEDBACK_STATUSES,
      ),
    ) as cursor:
      rows = list(await cursor.fetchall())
    return await self._verified(debate_id, rows)

  async def resolve_claim(
    self,
    claim_id: str,
    resolution: ClaimResolution,
    *,
    intervention_id: str,
    resolved_at: datetime,
  ) -> VerifiedClaim | None:
    """Move a `contradicted` claim forward to `resolution`; the updated
    claim, or `None` when nothing changed (unknown or not contradicted
    claim, same resolution, or a downgrade from `corrected`)."""
    debate_id = await self._contradicted_debate(claim_id)
    if debate_id is None:
      return None
    moved = await self._move_forward(
      claim_id, resolution, intervention_id, resolved_at
    )
    await self._conn.commit()
    return await self._claim(debate_id, claim_id) if moved else None

  async def apply_correction(
    self,
    claim_id: str,
    resolution: ClaimResolution,
    *,
    intervention_id: str,
    ref: str,
    resolved_at: datetime,
  ) -> VerifiedClaim | None:
    """Record the intervention → claim relationship (the first one per
    pair is kept) and move the claim forward, in one transaction."""
    debate_id = await self._contradicted_debate(claim_id)
    if debate_id is None:
      return None
    try:
      moved = await self._record(
        debate_id, claim_id, resolution, intervention_id, ref, resolved_at
      )
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()
    return await self._claim(debate_id, claim_id) if moved else None

  async def record_correction(
    self,
    claim_id: str,
    resolution: ClaimResolution,
    *,
    intervention_id: str,
    ref: str,
    resolved_at: datetime,
  ) -> bool:
    """`apply_correction` without committing (inside a caller-owned
    transaction); whether the claim's resolution moved."""
    debate_id = await self._contradicted_debate(claim_id)
    if debate_id is None:
      return False
    return await self._record(
      debate_id, claim_id, resolution, intervention_id, ref, resolved_at
    )

  async def _record(
    self,
    debate_id: str,
    claim_id: str,
    resolution: ClaimResolution,
    intervention_id: str,
    ref: str,
    resolved_at: datetime,
  ) -> bool:
    """The relationship row and the forward move (no commit)."""
    await self._conn.execute(
      'INSERT INTO intervention_corrections (debate_id, intervention_id,'
      ' claim_id, ref, kind, created_at) VALUES (?, ?, ?, ?, ?, ?)'
      ' ON CONFLICT (intervention_id, claim_id) DO NOTHING',
      (
        debate_id,
        intervention_id,
        claim_id,
        ref,
        resolution.value,
        resolved_at.isoformat(),
      ),
    )
    return await self._move_forward(
      claim_id, resolution, intervention_id, resolved_at
    )

  async def list_corrections(
    self, debate_id: str
  ) -> list[InterventionCorrection]:
    async with self._conn.execute(
      'SELECT debate_id, intervention_id, claim_id, ref, kind, created_at'
      ' FROM intervention_corrections WHERE debate_id = ? ORDER BY rowid',
      (debate_id,),
    ) as cursor:
      rows = list(await cursor.fetchall())
    return [
      InterventionCorrection(
        debate_id=row[0],
        intervention_id=row[1],
        claim_id=row[2],
        ref=row[3],
        kind=ClaimResolution(row[4]),
        created_at=datetime.fromisoformat(row[5]),
      )
      for row in rows
    ]

  async def _contradicted_debate(self, claim_id: str) -> str | None:
    """The debate of a `contradicted` claim, else `None`."""
    async with self._conn.execute(
      'SELECT debate_id, status FROM claims WHERE id = ?', (claim_id,)
    ) as cursor:
      row = await cursor.fetchone()
    if row is None or row[1] != VerificationStatus.CONTRADICTED.value:
      return None
    return str(row[0])

  async def _move_forward(
    self,
    claim_id: str,
    resolution: ClaimResolution,
    intervention_id: str,
    resolved_at: datetime,
  ) -> bool:
    """Upgrade the claim's resolution (no commit); whether it moved."""
    async with self._conn.execute(
      'SELECT resolution FROM claims WHERE id = ?', (claim_id,)
    ) as cursor:
      row = await cursor.fetchone()
    if row is None:
      return False
    current = ClaimResolution(row[0])
    if RESOLUTION_RANK[resolution] <= RESOLUTION_RANK[current]:
      return False
    await self._conn.execute(
      'UPDATE claims SET resolution = ?, resolved_by_intervention_id = ?,'
      ' resolved_at = ? WHERE id = ?',
      (resolution.value, intervention_id, resolved_at.isoformat(), claim_id),
    )
    return True

  async def _claim(self, debate_id: str, claim_id: str) -> VerifiedClaim:
    async with self._conn.execute(
      f'SELECT {_CLAIM_COLUMNS} FROM claims WHERE id = ?', (claim_id,)
    ) as cursor:
      rows = list(await cursor.fetchall())
    [updated] = await self._verified(debate_id, rows)
    return updated

  async def _verified(
    self, debate_id: str, rows: list[Any]
  ) -> list[VerifiedClaim]:
    ids = [row[0] for row in rows]
    evidence = await self._evidence(ids)
    external = await self._external_evidence(ids)
    refs = await self._refs(debate_id) if rows else {}
    return [
      _to_verified(
        row,
        evidence.get(row[0], ()),
        refs.get(row[0]),
        external.get(row[0], ()),
      )
      for row in rows
    ]

  async def _external_evidence(
    self, claim_ids: list[str]
  ) -> dict[str, tuple[ExternalEvidenceRef, ...]]:
    if not claim_ids:
      return {}
    placeholders = ', '.join('?' for _ in claim_ids)
    async with self._conn.execute(
      'SELECT e.claim_id, e.marker, e.relation, s.source_id, s.url,'
      ' s.title, s.publisher, s.published_date, s.retrieved_at, s.excerpt,'
      ' s.source_kind FROM claim_external_evidence e'
      ' JOIN external_sources s'
      ' ON s.debate_id = e.debate_id AND s.source_id = e.source_id'
      f' WHERE e.claim_id IN ({placeholders})'
      ' ORDER BY e.claim_id, e.position',
      claim_ids,
    ) as cursor:
      rows = await cursor.fetchall()
    grouped: dict[str, list[ExternalEvidenceRef]] = {}
    for row in rows:
      grouped.setdefault(row[0], []).append(
        ExternalEvidenceRef(
          marker=row[1],
          relation=EvidenceRelation(row[2]),
          source_id=row[3],
          url=row[4],
          title=row[5],
          publisher=row[6],
          published_date=(
            None if row[7] is None else date.fromisoformat(row[7])
          ),
          retrieved_at=datetime.fromisoformat(row[8]),
          excerpt=row[9],
          source_kind=row[10],
        )
      )
    return {claim_id: tuple(refs) for claim_id, refs in grouped.items()}

  async def _refs(self, debate_id: str) -> dict[str, str]:
    async with self._conn.execute(
      'SELECT id FROM claims WHERE debate_id = ?'
      ' ORDER BY round_number, position',
      (debate_id,),
    ) as cursor:
      rows = await cursor.fetchall()
    return assign_claim_refs(row[0] for row in rows)

  async def _resolutions(
    self, debate_id: str, round_number: int
  ) -> dict[str, tuple[Any, ...]]:
    async with self._conn.execute(
      'SELECT id, resolution, resolved_by_intervention_id, resolved_at'
      ' FROM claims WHERE debate_id = ? AND round_number = ?'
      ' AND resolution != ?',
      (debate_id, round_number, ClaimResolution.OPEN.value),
    ) as cursor:
      rows = await cursor.fetchall()
    return {row[0]: tuple(row[1:]) for row in rows}

  async def save_attempt(self, attempt: VerificationAttempt) -> None:
    try:
      await self._conn.execute(
        f'INSERT OR REPLACE INTO verification_attempts ({_ATTEMPT_COLUMNS})'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (
          attempt.debate_id,
          attempt.round_number,
          attempt.attempt,
          attempt.status.value,
          attempt.error,
          None if attempt.cost_eur is None else str(attempt.cost_eur),
          attempt.started_at.isoformat(),
          _iso(attempt.completed_at),
        ),
      )
    except sqlite3.IntegrityError as error:
      await self._conn.rollback()
      raise DebateNotFoundError(attempt.debate_id) from error
    except BaseException:
      await self._conn.rollback()
      raise
    await self._conn.commit()

  async def list_attempts(
    self, debate_id: str, *, round_number: int | None = None
  ) -> list[VerificationAttempt]:
    query = (
      f'SELECT {_ATTEMPT_COLUMNS} FROM verification_attempts'
      ' WHERE debate_id = ?'
    )
    params: list[Any] = [debate_id]
    if round_number is not None:
      query += ' AND round_number = ?'
      params.append(round_number)
    query += ' ORDER BY round_number, attempt'
    async with self._conn.execute(query, params) as cursor:
      rows = await cursor.fetchall()
    return [
      VerificationAttempt(
        debate_id=row[0],
        round_number=row[1],
        attempt=row[2],
        status=RoundVerificationStatus(row[3]),
        error=row[4],
        cost_eur=None if row[5] is None else Decimal(row[5]),
        started_at=datetime.fromisoformat(row[6]),
        completed_at=None if row[7] is None else datetime.fromisoformat(row[7]),
      )
      for row in rows
    ]

  async def get_cached(self, cache_key: str) -> CachedVerdict | None:
    async with self._conn.execute(
      'SELECT cache_key, status, explanation, uncertainty, evidence, model,'
      ' created_at, flags FROM verification_cache WHERE cache_key = ?',
      (cache_key,),
    ) as cursor:
      row = await cursor.fetchone()
    if row is None:
      return None
    return CachedVerdict(
      cache_key=row[0],
      status=VerificationStatus(row[1]),
      explanation=row[2],
      uncertainty=Uncertainty(row[3]),
      evidence=_EVIDENCE.validate_json(row[4]),
      model=row[5],
      created_at=datetime.fromisoformat(row[6]),
      flags=_flags(row[7]),
    )

  async def put_cached(self, entry: CachedVerdict) -> None:
    await self._conn.execute(
      'INSERT OR REPLACE INTO verification_cache (cache_key, status,'
      ' explanation, uncertainty, evidence, model, created_at, flags)'
      ' VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
      (
        entry.cache_key,
        entry.status.value,
        entry.explanation,
        entry.uncertainty.value,
        _EVIDENCE.dump_json(entry.evidence).decode(),
        entry.model,
        entry.created_at.isoformat(),
        _flags_json(entry.flags),
      ),
    )
    await self._conn.commit()

  async def get_cached_extraction(self, cache_key: str) -> str | None:
    async with self._conn.execute(
      'SELECT output FROM claim_extraction_cache WHERE cache_key = ?',
      (cache_key,),
    ) as cursor:
      row = await cursor.fetchone()
    return None if row is None else str(row[0])

  async def put_cached_extraction(
    self, cache_key: str, output: str, *, model: str
  ) -> None:
    await self._conn.execute(
      'INSERT OR REPLACE INTO claim_extraction_cache'
      ' (cache_key, output, model, created_at) VALUES (?, ?, ?, ?)',
      (cache_key, output, model, utc_now().isoformat()),
    )
    await self._conn.commit()

  async def _upsert_round(self, verification: RoundVerification) -> None:
    await self._conn.execute(
      f'INSERT OR REPLACE INTO round_verifications ({_ROUND_COLUMNS})'
      ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
      (
        verification.debate_id,
        verification.round_number,
        verification.status.value,
        verification.model,
        verification.error,
        verification.claim_count,
        None if verification.cost_eur is None else str(verification.cost_eur),
        verification.started_at.isoformat(),
        _iso(verification.completed_at),
        verification.attempt,
      ),
    )

  async def _evidence(
    self, claim_ids: list[str]
  ) -> dict[str, tuple[EvidenceRef, ...]]:
    if not claim_ids:
      return {}
    placeholders = ', '.join('?' for _ in claim_ids)
    async with self._conn.execute(
      f'SELECT {_EVIDENCE_COLUMNS} FROM claim_evidence'
      f' WHERE claim_id IN ({placeholders}) ORDER BY claim_id, position',
      claim_ids,
    ) as cursor:
      rows = await cursor.fetchall()
    grouped: dict[str, list[EvidenceRef]] = {}
    for row in rows:
      grouped.setdefault(row[0], []).append(
        EvidenceRef(
          marker=row[2],
          document_id=row[3],
          chunk_id=row[4],
          filename=row[5],
          party_id=row[6],
          excerpt=row[7],
          relation=EvidenceRelation(row[8]),
          publication_date=(
            None if row[9] is None else date.fromisoformat(row[9])
          ),
          document_version=row[10],
        )
      )
    return {claim_id: tuple(refs) for claim_id, refs in grouped.items()}


def _check_round(
  verification: RoundVerification,
  claims: Sequence[Claim],
  verdicts: Sequence[ClaimVerdict],
) -> None:
  key = (verification.debate_id, verification.round_number)
  if any((c.debate_id, c.round_number) != key for c in claims):
    raise ValueError('every claim must belong to the saved round')
  ids = {c.id for c in claims}
  if len(ids) != len(claims):
    raise ValueError('claim ids must be unique')
  if any(v.claim_id not in ids for v in verdicts):
    raise ValueError('a verdict references a claim outside the round')
  if len({v.claim_id for v in verdicts}) != len(verdicts):
    raise ValueError('at most one verdict per claim')


def _claim_row(
  position: int,
  claim: Claim,
  verdict: ClaimVerdict | None,
  kept: dict[str, tuple[Any, ...]],
) -> tuple[Any, ...]:
  resolution: tuple[Any, ...] = (ClaimResolution.OPEN.value, None, None)
  if (
    verdict is not None
    and verdict.status is VerificationStatus.CONTRADICTED
    and claim.id in kept
  ):
    resolution = kept[claim.id]
  return (
    claim.id,
    claim.debate_id,
    claim.round_number,
    position,
    claim.intervention_id,
    claim.speaker_id,
    claim.party_id,
    claim.target_party_id,
    claim.kind.value,
    claim.quote,
    claim.text,
    None if verdict is None else verdict.status.value,
    None if verdict is None else verdict.explanation,
    None if verdict is None else verdict.uncertainty.value,
    None if verdict is None else verdict.model,
    None if verdict is None else verdict.cache_key,
    0 if verdict is None else int(verdict.from_cache),
    None if verdict is None else verdict.verified_at.isoformat(),
    *resolution,
    _flags_json(() if verdict is None else verdict.flags),
  )


def _to_round(row: Any) -> RoundVerification:
  return RoundVerification(
    debate_id=row[0],
    round_number=row[1],
    status=RoundVerificationStatus(row[2]),
    model=row[3],
    error=row[4],
    claim_count=row[5],
    cost_eur=None if row[6] is None else Decimal(row[6]),
    started_at=datetime.fromisoformat(row[7]),
    completed_at=None if row[8] is None else datetime.fromisoformat(row[8]),
    attempt=row[9],
  )


def _iso(value: datetime | None) -> str | None:
  return None if value is None else value.isoformat()


def _to_verified(
  row: Any,
  evidence: tuple[EvidenceRef, ...],
  ref: str | None,
  external: tuple[ExternalEvidenceRef, ...] = (),
) -> VerifiedClaim:
  claim = Claim(
    id=row[0],
    debate_id=row[1],
    round_number=row[2],
    intervention_id=row[4],
    speaker_id=row[5],
    party_id=row[6],
    target_party_id=row[7],
    kind=ClaimKind(row[8]),
    quote=row[9],
    text=row[10],
  )
  tracking: dict[str, Any] = {
    'ref': ref,
    'resolution': ClaimResolution(row[18]),
    'resolved_by_intervention_id': row[19],
    'resolved_at': None if row[20] is None else datetime.fromisoformat(row[20]),
  }
  if row[11] is None:
    return VerifiedClaim.model_validate({'claim': claim, **tracking})
  verdict = ClaimVerdict(
    claim_id=claim.id,
    status=VerificationStatus(row[11]),
    explanation=row[12],
    uncertainty=Uncertainty(row[13]),
    evidence=evidence,
    external_evidence=external,
    model=row[14],
    cache_key=row[15],
    from_cache=bool(row[16]),
    verified_at=datetime.fromisoformat(row[17]),
    flags=_flags(row[21]),
  )
  return VerifiedClaim.model_validate(
    {'claim': claim, 'verdict': verdict, **tracking}
  )


def _flags_json(flags: Sequence[VerdictFlag]) -> str:
  return json.dumps([f.value for f in flags])


def _flags(raw: str | None) -> tuple[VerdictFlag, ...]:
  return tuple(VerdictFlag(f) for f in json.loads(raw or '[]'))
