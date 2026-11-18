from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import aiosqlite
import pytest

from agora.debate.errors import DebateNotFoundError
from agora.debate.models import Debate, Intervention, InterventionKind
from agora.orchestration.corrections import CorrectionMarker, parse_markers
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
  ClaimResolution,
  ClaimVerdict,
  EvidenceRef,
  EvidenceRelation,
  RoundVerification,
  RoundVerificationStatus,
  Uncertainty,
  VerdictFlag,
  VerificationAttempt,
  VerificationStatus,
  VerifiedClaim,
  assign_claim_refs,
  claim_ref,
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


def _contradicted(claim_id: str) -> ClaimVerdict:
  return _verdict(
    claim_id,
    status=VerificationStatus.CONTRADICTED,
    evidence=(_evidence(EvidenceRelation.CONTRADICTS),),
  )


def _insufficient(claim_id: str) -> ClaimVerdict:
  return _verdict(
    claim_id,
    status=VerificationStatus.INSUFFICIENT_EVIDENCE,
    evidence=(),
  )


async def test_resolutions_only_move_forward(
  repo: SqliteVerificationRepository,
) -> None:
  await repo.save_round(
    _round(),
    [_claim('c1'), _claim('c2', intervention_id='i2', speaker_id='ufs')],
    [_contradicted('c1'), _insufficient('c2')],
  )

  acknowledged = await repo.resolve_claim(
    'c1', ClaimResolution.ACKNOWLEDGED, intervention_id='i2', resolved_at=T0
  )
  again = await repo.resolve_claim(
    'c1', ClaimResolution.ACKNOWLEDGED, intervention_id='i1', resolved_at=T1
  )
  corrected = await repo.resolve_claim(
    'c1', ClaimResolution.CORRECTED, intervention_id='i1', resolved_at=T1
  )
  downgrade = await repo.resolve_claim(
    'c1', ClaimResolution.ACKNOWLEDGED, intervention_id='i2', resolved_at=T0
  )
  insufficient = await repo.resolve_claim(
    'c2', ClaimResolution.CORRECTED, intervention_id='i2', resolved_at=T0
  )
  unknown = await repo.resolve_claim(
    'nope', ClaimResolution.CORRECTED, intervention_id='i2', resolved_at=T0
  )

  assert acknowledged is not None
  assert acknowledged.resolution is ClaimResolution.ACKNOWLEDGED
  assert again is None and downgrade is None
  assert insufficient is None and unknown is None
  assert corrected is not None
  assert (corrected.resolved_by_intervention_id, corrected.resolved_at) == (
    'i1',
    T1,
  )
  c1, c2 = await repo.list_claims('debate-1')
  assert c1 == corrected
  assert c1.ref == claim_ref('c1')
  assert c2.resolution is ClaimResolution.OPEN
  assert c2.resolved_by_intervention_id is None


async def test_resaving_a_round_keeps_resolutions_of_contradicted_claims(
  repo: SqliteVerificationRepository,
) -> None:
  claims = [_claim('c1'), _claim('c2', intervention_id='i2')]
  await repo.save_round(
    _round(), claims, [_contradicted('c1'), _contradicted('c2')]
  )
  for claim_id in ('c1', 'c2'):
    await repo.resolve_claim(
      claim_id, ClaimResolution.CORRECTED, intervention_id='i2', resolved_at=T1
    )

  await repo.save_round(_round(), claims, [_contradicted('c1'), _verdict('c2')])

  c1, c2 = await repo.list_claims('debate-1')
  assert (c1.resolution, c1.resolved_by_intervention_id) == (
    ClaimResolution.CORRECTED,
    'i2',
  )
  # No longer contradicted: nothing left to resolve.
  assert c2.resolution is ClaimResolution.OPEN


async def test_feedback_candidates_come_only_from_completed_rounds(
  repo: SqliteVerificationRepository,
) -> None:
  await repo.save_round(
    _round(claim_count=3),
    [
      _claim('c1'),
      _claim('c2', intervention_id='i2'),
      _claim('c3', intervention_id='i2'),
    ],
    [_contradicted('c1'), _insufficient('c2'), _verdict('c3')],
  )
  for number, status in (
    (2, RoundVerificationStatus.SKIPPED),
    (3, RoundVerificationStatus.FAILED),
    (4, RoundVerificationStatus.NOT_APPLICABLE),
  ):
    await repo.save_round(
      _round(round_number=number, status=status, claim_count=1),
      [_claim(f'r{number}', round_number=number)],
      [_contradicted(f'r{number}')],
    )
  await repo.save_round(
    _round(round_number=5, claim_count=1),
    [_claim('c5', round_number=5)],
    [_contradicted('c5')],
  )

  before_five = await repo.list_feedback_candidates('debate-1', before_round=5)
  before_six = await repo.list_feedback_candidates('debate-1', before_round=6)

  assert [c.claim.id for c in before_five] == ['c1', 'c2']
  assert [c.claim.id for c in before_six] == ['c1', 'c2', 'c5']


def test_claim_refs_are_short_stable_and_unique_in_a_debate() -> None:
  first = 'clm-abcdef0123456789'
  colliding = 'clm-abcdef9876543210'
  other = 'clm-0011223344556677'

  refs = assign_claim_refs([first, other, colliding])

  assert refs[first] == claim_ref(first) == 'V-abcdef'
  assert refs[other] == 'V-001122'
  # The later colliding claim gets a longer reference; earlier ones keep
  # theirs.
  assert refs[colliding] == 'V-abcdef9'
  assert assign_claim_refs([first, other]) == {
    first: 'V-abcdef',
    other: 'V-001122',
  }
  assert claim_ref('c1').startswith('V-') and len(claim_ref('c1')) == 8


async def test_v10_reads_v9_claims_as_open(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await _v10_setup(conn)
    await apply_migrations(conn)
    repo = SqliteVerificationRepository(conn)
    [claim] = await repo.list_feedback_candidates('d1', before_round=2)
  finally:
    await conn.close()

  assert claim.resolution is ClaimResolution.OPEN
  assert claim.resolved_by_intervention_id is None
  assert claim.resolved_at is None
  assert claim.ref == 'V-001122'


async def _v10_setup(conn: aiosqlite.Connection) -> None:
  for version, sql in enumerate(MIGRATIONS[:9], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.executescript(
    """
    INSERT INTO debates (id, topic, config, status, created_at)
      VALUES ('d1', 'Tema', '{}', 'finished', '2026-06-01T10:00:00+00:00');
    INSERT INTO interventions (id, debate_id, round_number, sequence,
      speaker_id, kind, content, addressed_to, citations, created_at)
      VALUES ('i1', 'd1', 1, 1, 'pfn', 'opening', 'Texto', '[]', '[]',
      '2026-06-01T10:00:00+00:00');
    INSERT INTO round_verifications (debate_id, round_number, status,
      claim_count, started_at)
      VALUES ('d1', 1, 'completed', 1, '2026-06-01T10:00:00+00:00');
    INSERT INTO claims (id, debate_id, round_number, position,
      intervention_id, speaker_id, kind, quote, text, status, explanation,
      uncertainty, verified_at)
      VALUES ('clm-00112233445566ff', 'd1', 1, 0, 'i1', 'pfn', 'factual',
      'Texto', 'Texto', 'contradicted', 'No.', 'low',
      '2026-06-01T10:00:00+00:00');
    INSERT INTO claim_evidence (claim_id, position, marker, document_id,
      chunk_id, filename, excerpt, relation)
      VALUES ('clm-00112233445566ff', 0, 'E1', 'doc', 'doc:0', 'a.txt',
      'Texto', 'contradicts');
    """
  )


async def test_flags_and_evidence_snapshots_round_trip(
  repo: SqliteVerificationRepository,
) -> None:
  dated = _evidence(EvidenceRelation.SUPPORTS).model_copy(
    update={'publication_date': date(2023, 5, 10), 'document_version': 'v2'}
  )
  flags = (VerdictFlag.UNDATED_SOURCE, VerdictFlag.MULTIPLE_VERSIONS)
  verdict = _verdict('c1', evidence=(dated,), flags=flags)
  await repo.save_round(_round(claim_count=1), [_claim('c1')], [verdict])
  await repo.put_cached(
    CachedVerdict(
      cache_key=KEY,
      status=VerificationStatus.SUPPORTED,
      explanation='Sí.',
      uncertainty=Uncertainty.MEDIUM,
      evidence=(dated,),
      flags=flags,
      model='fake/fact-check',
    )
  )

  [stored] = await repo.list_claims('debate-1')
  cached = await repo.get_cached(KEY)

  assert stored.verdict is not None
  assert stored.verdict.flags == flags
  [evidence] = stored.verdict.evidence
  assert evidence.publication_date == date(2023, 5, 10)
  assert evidence.document_version == 'v2'
  assert cached is not None
  assert cached.flags == flags
  assert cached.evidence[0].publication_date == date(2023, 5, 10)


async def test_v11_reads_older_claims_and_cache_without_flags(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await _v10_setup(conn)
    await conn.executescript(
      f"""
      INSERT INTO verification_cache (cache_key, status, explanation,
        uncertainty, evidence, model, created_at)
        VALUES ('{KEY}', 'insufficient_evidence', 'No.', 'high', '[]',
        'fake/fact-check', '2026-06-01T10:00:00+00:00');
      """
    )
    await apply_migrations(conn)
    repo = SqliteVerificationRepository(conn)
    [claim] = await repo.list_claims('d1')
    cached = await repo.get_cached(KEY)
  finally:
    await conn.close()

  assert claim.verdict is not None
  assert claim.verdict.flags == ()
  [evidence] = claim.verdict.evidence
  assert evidence.publication_date is None
  assert evidence.document_version is None
  assert cached is not None
  assert cached.flags == ()


async def test_apply_correction_records_the_relationship_and_resolves(
  repo: SqliteVerificationRepository,
) -> None:
  await repo.save_round(
    _round(),
    [_claim('c1'), _claim('c2', intervention_id='i2', speaker_id='ufs')],
    [_contradicted('c1'), _insufficient('c2')],
  )
  ref = claim_ref('c1')

  acknowledged = await repo.apply_correction(
    'c1',
    ClaimResolution.ACKNOWLEDGED,
    intervention_id='i1',
    ref=ref,
    resolved_at=T0,
  )
  again = await repo.apply_correction(
    'c1',
    ClaimResolution.ACKNOWLEDGED,
    intervention_id='i1',
    ref=ref,
    resolved_at=T1,
  )
  corrected = await repo.apply_correction(
    'c1',
    ClaimResolution.CORRECTED,
    intervention_id='i2',
    ref=ref,
    resolved_at=T1,
  )
  insufficient = await repo.apply_correction(
    'c2',
    ClaimResolution.CORRECTED,
    intervention_id='i2',
    ref=claim_ref('c2'),
    resolved_at=T1,
  )

  assert acknowledged is not None
  assert acknowledged.resolution is ClaimResolution.ACKNOWLEDGED
  assert again is None and insufficient is None
  assert corrected is not None
  assert corrected.resolution is ClaimResolution.CORRECTED
  assert corrected.resolved_by_intervention_id == 'i2'
  corrections = await repo.list_corrections('debate-1')
  # One row per intervention and claim; never for a non-contradicted one.
  assert [
    (c.intervention_id, c.claim_id, c.ref, c.kind) for c in corrections
  ] == [
    ('i1', 'c1', ref, ClaimResolution.ACKNOWLEDGED),
    ('i2', 'c1', ref, ClaimResolution.CORRECTED),
  ]
  assert corrections[0].created_at == T0


async def test_v15_keeps_historical_marker_content_and_resolutions(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    for version, sql in enumerate(MIGRATIONS[:14], start=1):
      await conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    await conn.executescript(
      """
      INSERT INTO debates (id, topic, config, status, created_at)
        VALUES ('d1', 'Tema', '{}', 'finished', '2026-06-01T10:00:00+00:00');
      INSERT INTO interventions (id, debate_id, round_number, sequence,
        speaker_id, kind, content, addressed_to, citations, created_at)
        VALUES ('i1', 'd1', 1, 1, 'pfn', 'opening', 'Texto', '[]', '[]',
        '2026-06-01T10:00:00+00:00'),
        ('i2', 'd1', 2, 2, 'pfn', 'reply',
        '[RECTIFICO V-001122] Rectifico: no la mantengo.', '[]', '[]',
        '2026-06-01T10:05:00+00:00');
      INSERT INTO round_verifications (debate_id, round_number, status,
        claim_count, started_at)
        VALUES ('d1', 1, 'completed', 1, '2026-06-01T10:00:00+00:00');
      INSERT INTO claims (id, debate_id, round_number, position,
        intervention_id, speaker_id, kind, quote, text, status, explanation,
        uncertainty, verified_at, resolution, resolved_by_intervention_id,
        resolved_at)
        VALUES ('clm-00112233445566ff', 'd1', 1, 0, 'i1', 'pfn', 'factual',
        'Texto', 'Texto', 'contradicted', 'No.', 'low',
        '2026-06-01T10:00:00+00:00', 'corrected', 'i2',
        '2026-06-01T10:05:00+00:00');
      INSERT INTO claim_evidence (claim_id, position, marker, document_id,
        chunk_id, filename, excerpt, relation)
        VALUES ('clm-00112233445566ff', 0, 'E1', 'doc', 'doc:0', 'a.txt',
        'Texto', 'contradicts');
      """
    )
    await apply_migrations(conn)
    repo = SqliteVerificationRepository(conn)
    [claim] = await repo.list_claims('d1')
    corrections = await repo.list_corrections('d1')
    [_, historical] = await SqliteDebateRepository(conn).list_interventions(
      'd1'
    )
  finally:
    await conn.close()

  assert claim.resolution is ClaimResolution.CORRECTED
  assert claim.resolved_by_intervention_id == 'i2'
  # No backfill: old rows keep their markers in `content`, still readable.
  assert corrections == []
  assert parse_markers(historical.content) == [
    CorrectionMarker('V-001122', ClaimResolution.CORRECTED)
  ]
