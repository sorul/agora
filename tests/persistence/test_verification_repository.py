from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import aiosqlite
import pytest

from agora.debate.errors import DebateNotFoundError
from agora.debate.models import Debate, Intervention, InterventionKind
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.migrations import MIGRATIONS
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import (
  CachedVerdict,
  Claim,
  ClaimKind,
  ClaimVerdict,
  EvidenceRef,
  EvidenceRelation,
  RoundVerification,
  RoundVerificationStatus,
  Uncertainty,
  VerificationAttempt,
  VerificationStatus,
  VerifiedClaim,
)
from agora.verification.ports import VerificationRepository
from tests.persistence.conftest import DEFAULT_PARTIES, seed_parties

T0 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
T1 = datetime(2026, 6, 1, 10, 5, tzinfo=UTC)
KEY = 'a' * 64


@pytest.fixture
async def repo(conn: aiosqlite.Connection) -> SqliteVerificationRepository:
  await seed_parties(conn, *DEFAULT_PARTIES)
  debates = SqliteDebateRepository(conn)
  await debates.add(
    Debate(id='debate-1', topic='Vivienda', party_ids=('pfn', 'ufs'))
  )
  for n, speaker in enumerate(('pfn', 'ufs'), start=1):
    await debates.append_intervention(
      Intervention(
        id=f'i{n}',
        debate_id='debate-1',
        round_number=1,
        sequence=n,
        speaker_id=speaker,
        kind=InterventionKind.OPENING,
        content='El paro bajó un 3 % en 2024.',
      )
    )
  return SqliteVerificationRepository(conn)


def _claim(claim_id: str, **overrides: object) -> Claim:
  data: dict[str, object] = {
    'id': claim_id,
    'debate_id': 'debate-1',
    'round_number': 1,
    'intervention_id': 'i1',
    'speaker_id': 'pfn',
    'party_id': 'pfn',
    'kind': ClaimKind.FACTUAL,
    'quote': 'El paro bajó un 3 %',
    'text': 'El paro bajó un 3 % en 2024',
  }
  data.update(overrides)
  return Claim.model_validate(data)


def _evidence(relation: EvidenceRelation, marker: str = 'E1') -> EvidenceRef:
  return EvidenceRef(
    marker=marker,
    document_id='doc-1',
    chunk_id='doc-1:0000',
    filename='programa.pdf',
    party_id='pfn',
    excerpt='El paro bajó un 3 %.',
    relation=relation,
  )


def _verdict(claim_id: str, **overrides: object) -> ClaimVerdict:
  data: dict[str, object] = {
    'claim_id': claim_id,
    'status': VerificationStatus.SUPPORTED,
    'explanation': 'El fragmento lo recoge.',
    'uncertainty': Uncertainty.LOW,
    'evidence': (
      _evidence(EvidenceRelation.SUPPORTS),
      _evidence(EvidenceRelation.CONTEXT, 'E2'),
    ),
    'model': 'fake/fact-check',
    'cache_key': KEY,
    'verified_at': T1,
  }
  data.update(overrides)
  return ClaimVerdict.model_validate(data)


def _round(**overrides: object) -> RoundVerification:
  data: dict[str, object] = {
    'debate_id': 'debate-1',
    'round_number': 1,
    'status': RoundVerificationStatus.COMPLETED,
    'model': 'fake/fact-check',
    'claim_count': 2,
    'cost_eur': Decimal('0.0012'),
    'started_at': T0,
    'completed_at': T1,
  }
  data.update(overrides)
  return RoundVerification.model_validate(data)


def test_implements_port(repo: SqliteVerificationRepository) -> None:
  port: VerificationRepository = repo

  assert port is repo


async def test_round_trip_claims_verdicts_and_evidence(
  repo: SqliteVerificationRepository,
) -> None:
  first = _claim('c1')
  second = _claim(
    'c2',
    intervention_id='i2',
    speaker_id='ufs',
    party_id='ufs',
    target_party_id='pfn',
    kind=ClaimKind.PARTY_POSITION,
    quote='El paro',
    text='El PFN propone reducir el paro',
  )
  verdicts = [
    _verdict('c1'),
    _verdict(
      'c2',
      status=VerificationStatus.INSUFFICIENT_EVIDENCE,
      uncertainty=Uncertainty.HIGH,
      evidence=(),
      from_cache=True,
    ),
  ]

  await repo.save_round(_round(), [first, second], verdicts)

  assert await repo.get_round('debate-1', 1) == _round()
  assert await repo.list_rounds('debate-1') == [_round()]
  assert await repo.list_claims('debate-1') == [
    VerifiedClaim(claim=first, verdict=verdicts[0]),
    VerifiedClaim(claim=second, verdict=verdicts[1]),
  ]


async def test_claim_without_verdict_is_listed_alone(
  repo: SqliteVerificationRepository,
) -> None:
  await repo.save_round(_round(), [_claim('c1')], [])

  assert await repo.list_claims('debate-1', round_number=1) == [
    VerifiedClaim(claim=_claim('c1'))
  ]
  assert await repo.list_claims('debate-1', round_number=2) == []


async def test_resaving_a_round_replaces_its_claims(
  repo: SqliteVerificationRepository,
) -> None:
  await repo.save_round(_round(), [_claim('c1'), _claim('c2')], [])
  await repo.save_round(_round(claim_count=1), [_claim('c1')], [_verdict('c1')])
  await repo.save_round(_round(claim_count=1), [_claim('c1')], [_verdict('c1')])

  claims = await repo.list_claims('debate-1')

  assert claims == [VerifiedClaim(claim=_claim('c1'), verdict=_verdict('c1'))]
  assert (await repo.get_round('debate-1', 1)) == _round(claim_count=1)


async def test_save_round_rejects_inconsistent_input(
  repo: SqliteVerificationRepository,
) -> None:
  with pytest.raises(ValueError):
    await repo.save_round(_round(), [_claim('c1')], [_verdict('other')])
  with pytest.raises(ValueError):
    await repo.save_round(_round(), [_claim('c1', round_number=2)], [])

  assert await repo.get_round('debate-1', 1) is None


async def test_failed_save_rolls_back(
  repo: SqliteVerificationRepository,
) -> None:
  await repo.save_round(_round(), [_claim('c1')], [_verdict('c1')])

  with pytest.raises(DebateNotFoundError):
    await repo.save_round(
      _round(status=RoundVerificationStatus.FAILED),
      [_claim('c9', intervention_id='missing')],
      [],
    )

  assert (await repo.get_round('debate-1', 1)) == _round()
  assert len(await repo.list_claims('debate-1')) == 1


async def test_upsert_round_tracks_status_without_claims(
  repo: SqliteVerificationRepository,
) -> None:
  pending = RoundVerification(
    debate_id='debate-1', round_number=2, started_at=T0
  )
  failed = pending.model_copy(
    update={
      'status': RoundVerificationStatus.FAILED,
      'error': 'invalid_output',
      'completed_at': T1,
    }
  )

  await repo.upsert_round(pending)
  assert await repo.get_round('debate-1', 2) == pending
  await repo.upsert_round(failed)

  assert await repo.get_round('debate-1', 2) == failed
  assert await repo.get_round('debate-1', 3) is None


async def test_unknown_debate_is_rejected(
  repo: SqliteVerificationRepository,
) -> None:
  with pytest.raises(DebateNotFoundError):
    await repo.upsert_round(_round(debate_id='nope'))


async def test_cache_hit_and_miss(repo: SqliteVerificationRepository) -> None:
  entry = CachedVerdict(
    cache_key=KEY,
    status=VerificationStatus.CONTRADICTED,
    explanation='El fragmento indica lo contrario.',
    uncertainty=Uncertainty.MEDIUM,
    evidence=(_evidence(EvidenceRelation.CONTRADICTS),),
    model='fake/fact-check',
    created_at=T0,
  )

  assert await repo.get_cached(KEY) is None
  await repo.put_cached(entry)
  await repo.put_cached(entry)

  assert await repo.get_cached(KEY) == entry
  assert await repo.get_cached('b' * 64) is None


async def test_v8_upgrades_v7_database(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:7], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.execute(
    'INSERT INTO debates (id, topic, config, status, created_at)'
    " VALUES ('d1', 'Tema', '{}', 'finished', '2026-06-01T10:00:00+00:00')"
  )
  await conn.commit()

  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    repo = SqliteVerificationRepository(conn)
    rounds = await repo.list_rounds('d1')
    claims = await repo.list_claims('d1')
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert rounds == []
  assert claims == []


async def test_v9_keeps_v8_round_verifications_readable(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:8], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.execute(
    'INSERT INTO debates (id, topic, config, status, created_at)'
    " VALUES ('d1', 'Tema', '{}', 'finished', '2026-06-01T10:00:00+00:00')"
  )
  await conn.execute(
    'INSERT INTO round_verifications (debate_id, round_number, status,'
    " claim_count, cost_eur, started_at) VALUES ('d1', 1, 'failed', 0,"
    " '0.5', '2026-06-01T10:00:00+00:00')"
  )
  await conn.commit()

  try:
    await apply_migrations(conn)
    repo = SqliteVerificationRepository(conn)
    [verification] = await repo.list_rounds('d1')
    attempts = await repo.list_attempts('d1')
  finally:
    await conn.close()

  # The single historical attempt is the state row; no history rows.
  assert verification.attempt == 1
  assert verification.status is RoundVerificationStatus.FAILED
  assert verification.cost_eur == Decimal('0.5')
  assert attempts == []


async def test_attempts_are_stored_once_per_attempt(
  repo: SqliteVerificationRepository,
) -> None:
  first = VerificationAttempt(debate_id='debate-1', round_number=1, attempt=1)
  await repo.save_attempt(first)
  done = first.model_copy(
    update={
      'status': RoundVerificationStatus.FAILED,
      'error': 'timeout',
      'cost_eur': Decimal('0.25'),
      'completed_at': first.started_at,
    }
  )
  await repo.save_attempt(done)
  second = VerificationAttempt(debate_id='debate-1', round_number=1, attempt=2)
  await repo.save_attempt(second)

  assert await repo.list_attempts('debate-1') == [done, second]
  assert await repo.list_attempts('debate-1', round_number=2) == []
  with pytest.raises(DebateNotFoundError):
    await repo.save_attempt(first.model_copy(update={'debate_id': 'nope'}))
