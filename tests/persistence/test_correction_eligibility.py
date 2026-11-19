"""Which structured corrections a turn may make: the eligibility rules of
`plan_corrections`, independent of any wording (SQLite under
`tmp_path`)."""

import aiosqlite
import pytest

from agora.debate.models import Debate, Intervention, InterventionKind
from agora.orchestration.correction_stream import CorrectionMarker
from agora.orchestration.corrections import (
  plan_corrections,
  record_corrections,
)
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import ClaimResolution, claim_ref
from tests.persistence.conftest import DEFAULT_PARTIES, seed_parties
from tests.persistence.test_verification_repository import (
  _claim,
  _contradicted,
  _insufficient,
  _round,
  _verdict,
)

CORRECTED = ClaimResolution.CORRECTED
ACKNOWLEDGED = ClaimResolution.ACKNOWLEDGED
# Wording that no lexicon would recognise as a rectification.
UNUSUAL = 'Vuelvo sobre aquel dato: la documentación no lo avala.'


def turn(
  intervention_id: str, round_number: int, sequence: int, speaker: str = 'pfn'
) -> Intervention:
  return Intervention(
    id=intervention_id,
    debate_id='debate-1',
    round_number=round_number,
    sequence=sequence,
    speaker_id=speaker,
    kind=InterventionKind.REPLY,
    content=UNUSUAL,
  )


@pytest.fixture
async def repo(conn: aiosqlite.Connection) -> SqliteVerificationRepository:
  """Round 1 (completed): `c1` own contradicted, `c2` of `ufs`
  contradicted, `c3` own supported, `c4` own insufficient evidence.
  Round 2 (completed): `c5` own contradicted."""
  await seed_parties(conn, *DEFAULT_PARTIES)
  debates = SqliteDebateRepository(conn)
  await debates.add(
    Debate(id='debate-1', topic='Vivienda', party_ids=('pfn', 'ufs'))
  )
  await debates.append_intervention(turn('i1', 1, 1))
  await debates.append_intervention(turn('i2', 1, 2, 'ufs'))
  await debates.append_intervention(turn('i3', 2, 3))
  verifications = SqliteVerificationRepository(conn)
  await verifications.save_round(
    _round(claim_count=4),
    [
      _claim('c1'),
      _claim('c2', intervention_id='i2', speaker_id='ufs', party_id='ufs'),
      _claim('c3'),
      _claim('c4'),
    ],
    [
      _contradicted('c1'),
      _contradicted('c2'),
      _verdict('c3'),
      _insufficient('c4'),
    ],
  )
  await verifications.save_round(
    _round(round_number=2, claim_count=1),
    [_claim('c5', round_number=2, intervention_id='i3')],
    [_contradicted('c5')],
  )
  return verifications


def marker(
  claim_id: str, resolution: ClaimResolution = CORRECTED
) -> CorrectionMarker:
  return CorrectionMarker(claim_ref(claim_id), resolution)


async def planned_ids(
  repo: SqliteVerificationRepository,
  intervention: Intervention,
  *markers: CorrectionMarker,
) -> list[str]:
  planned = await plan_corrections(repo, intervention, markers)
  return [p.claim_id for p in planned]


async def test_an_own_contradicted_claim_of_an_earlier_round_is_planned(
  repo: SqliteVerificationRepository,
) -> None:
  assert await planned_ids(repo, turn('i9', 2, 9), marker('c1')) == ['c1']


async def test_ineligible_references_are_ignored(
  repo: SqliteVerificationRepository,
) -> None:
  current = turn('i9', 2, 9)

  assert (
    await planned_ids(
      repo,
      current,
      marker('c2'),  # another party's claim
      marker('c3'),  # supported, not contradicted
      marker('c4'),  # insufficient evidence
      marker('c5'),  # the current round (not an earlier one)
      CorrectionMarker('V-000000', CORRECTED),  # unknown
    )
    == []
  )


async def test_another_speaker_cannot_correct_an_own_claim(
  repo: SqliteVerificationRepository,
) -> None:
  assert await planned_ids(repo, turn('i9', 2, 9, 'ufs'), marker('c1')) == []


async def test_a_later_round_may_correct_both_earlier_rounds(
  repo: SqliteVerificationRepository,
) -> None:
  later = turn('i9', 3, 9)

  assert await planned_ids(repo, later, marker('c1'), marker('c5')) == [
    'c1',
    'c5',
  ]


async def test_duplicate_markers_are_planned_once_with_the_strongest(
  repo: SqliteVerificationRepository,
) -> None:
  planned = await plan_corrections(
    repo,
    turn('i9', 2, 9),
    [
      CorrectionMarker(claim_ref('c1'), ACKNOWLEDGED),
      CorrectionMarker(claim_ref('c1'), CORRECTED),
    ],
  )

  assert [(p.claim_id, p.marker.resolution) for p in planned] == [
    ('c1', CORRECTED)
  ]


async def test_an_acknowledgement_never_downgrades_a_correction(
  repo: SqliteVerificationRepository, conn: aiosqlite.Connection
) -> None:
  debates = SqliteDebateRepository(conn)
  first, second = turn('i9', 3, 9), turn('i10', 3, 10)
  for intervention, resolution in (
    (first, CORRECTED),
    (second, ACKNOWLEDGED),
  ):
    await debates.append_intervention(intervention)
    planned = await plan_corrections(
      repo, intervention, [CorrectionMarker(claim_ref('c1'), resolution)]
    )
    moved = await record_corrections(repo, intervention, planned)
    await conn.commit()
    assert moved == (['c1'] if intervention is first else [])

  [c1] = [c for c in await repo.list_claims('debate-1') if c.claim.id == 'c1']
  assert c1.resolution is CORRECTED
  assert c1.resolved_by_intervention_id == 'i9'
