from datetime import UTC, datetime
from decimal import Decimal

import aiosqlite
import pytest

from agora.debate.errors import (
  DebateNotFoundError,
  DuplicateInterventionError,
  InvalidStatusTransitionError,
  UnknownPartyError,
)
from agora.debate.models import (
  Debate,
  DebateConfig,
  DebateStatus,
  EvidenceStatus,
  Intervention,
  InterventionKind,
)
from agora.debate.ports import DebateRepository
from agora.knowledge.models import Citation
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from tests.persistence.conftest import DEFAULT_PARTIES, seed_parties


@pytest.fixture
async def repository(conn: aiosqlite.Connection) -> SqliteDebateRepository:
  await seed_parties(conn, *DEFAULT_PARTIES)
  return SqliteDebateRepository(conn)


def make_debate() -> Debate:
  return Debate(
    id='debate-1',
    topic='Política de vivienda',
    party_ids=('mfc', 'pfn', 'ufs'),
    config=DebateConfig(rounds=2, max_cost_eur=Decimal('0.123456789')),
    created_at=datetime(2026, 6, 1, 10, 30, 15, 123456, tzinfo=UTC),
  )


def make_intervention(sequence: int, **overrides: object) -> Intervention:
  data: dict[str, object] = {
    'id': f'i-{sequence}',
    'debate_id': 'debate-1',
    'round_number': 1,
    'sequence': sequence,
    'speaker_id': 'pfn',
    'kind': InterventionKind.REPLY,
    'content': f'Intervención {sequence}',
    'addressed_to': ('ufs',),
    'citations': (
      Citation(
        document_id='doc-1',
        chunk_id='doc-1:0000',
        filename='pfn.pdf',
        page=12,
        section='Vivienda',
        excerpt='Parque público',
      ),
    ),
  }
  data.update(overrides)
  return Intervention.model_validate(data)


def test_implements_port(repository: SqliteDebateRepository) -> None:
  port: DebateRepository = repository

  assert port is repository


async def test_round_trips_debate_losslessly(
  repository: SqliteDebateRepository,
) -> None:
  debate = make_debate()

  await repository.add(debate)

  assert await repository.get('debate-1') == debate
  assert await repository.get('missing') is None


async def test_update_status(repository: SqliteDebateRepository) -> None:
  await repository.add(make_debate())

  await repository.update_status('debate-1', DebateStatus.RUNNING)

  stored = await repository.get('debate-1')
  assert stored is not None
  assert stored.status is DebateStatus.RUNNING
  assert stored.status_reason is None


async def test_update_status_stores_and_replaces_reason(
  repository: SqliteDebateRepository,
) -> None:
  await repository.add(make_debate())
  await repository.update_status('debate-1', DebateStatus.RUNNING)

  await repository.update_status(
    'debate-1', DebateStatus.PAUSED, reason='budget_exhausted'
  )
  paused = await repository.get('debate-1')
  await repository.update_status('debate-1', DebateStatus.RUNNING)
  running = await repository.get('debate-1')

  assert paused is not None
  assert paused.status is DebateStatus.PAUSED
  assert paused.status_reason == 'budget_exhausted'
  assert running is not None
  assert running.status_reason is None


async def test_update_status_rejects_an_invalid_transition(
  repository: SqliteDebateRepository,
) -> None:
  await repository.add(make_debate())

  with pytest.raises(InvalidStatusTransitionError) as raised:
    await repository.update_status(
      'debate-1', DebateStatus.FINISHED, reason='x'
    )

  stored = await repository.get('debate-1')
  assert stored is not None
  assert stored.status is DebateStatus.CREATED
  assert stored.status_reason is None
  assert raised.value.source is DebateStatus.CREATED
  assert raised.value.target is DebateStatus.FINISHED


async def test_terminal_debates_reject_every_status_write(
  repository: SqliteDebateRepository,
) -> None:
  await repository.add(make_debate())
  await repository.update_status('debate-1', DebateStatus.RUNNING)
  await repository.update_status('debate-1', DebateStatus.FINISHED)

  for status in DebateStatus:
    with pytest.raises(InvalidStatusTransitionError):
      await repository.update_status('debate-1', status)


async def test_same_state_write_replaces_the_reason(
  repository: SqliteDebateRepository,
) -> None:
  await repository.add(make_debate())
  await repository.update_status('debate-1', DebateStatus.RUNNING)
  await repository.update_status(
    'debate-1', DebateStatus.PAUSED, reason='budget_exhausted'
  )

  await repository.update_status(
    'debate-1', DebateStatus.PAUSED, reason='moderator_pause'
  )

  stored = await repository.get('debate-1')
  assert stored is not None
  assert stored.status_reason == 'moderator_pause'


async def test_historical_statuses_stay_readable(
  repository: SqliteDebateRepository, conn: aiosqlite.Connection
) -> None:
  await repository.add(make_debate())
  for status in DebateStatus:
    await conn.execute(
      'UPDATE debates SET status = ? WHERE id = ?',
      (status.value, 'debate-1'),
    )
    await conn.commit()
    stored = await repository.get('debate-1')
    assert stored is not None
    assert stored.status is status


async def test_update_status_of_missing_debate_raises(
  repository: SqliteDebateRepository,
) -> None:
  with pytest.raises(DebateNotFoundError):
    await repository.update_status('missing', DebateStatus.RUNNING)


async def test_round_trips_interventions_in_sequence_order(
  repository: SqliteDebateRepository,
) -> None:
  await repository.add(make_debate())
  interventions = [make_intervention(s) for s in (2, 0, 1)]
  for intervention in interventions:
    await repository.append_intervention(intervention)

  stored = await repository.list_interventions('debate-1')

  assert stored == sorted(interventions, key=lambda i: i.sequence)


async def test_lists_interventions_after_sequence_with_limit(
  repository: SqliteDebateRepository,
) -> None:
  await repository.add(make_debate())
  for sequence in range(5):
    await repository.append_intervention(make_intervention(sequence))

  after = await repository.list_interventions('debate-1', after_sequence=1)
  page = await repository.list_interventions(
    'debate-1', after_sequence=1, limit=2
  )
  first = await repository.list_interventions('debate-1', limit=1)

  assert [i.sequence for i in after] == [2, 3, 4]
  assert [i.sequence for i in page] == [2, 3]
  assert [i.sequence for i in first] == [0]


async def test_rejects_duplicate_sequence(
  repository: SqliteDebateRepository,
) -> None:
  await repository.add(make_debate())
  await repository.append_intervention(make_intervention(0))

  with pytest.raises(DuplicateInterventionError):
    await repository.append_intervention(make_intervention(0, id='other'))


async def test_enforces_foreign_key_to_debate(
  repository: SqliteDebateRepository,
) -> None:
  with pytest.raises(DebateNotFoundError):
    await repository.append_intervention(make_intervention(0))


async def test_participants_keep_configured_order(
  repository: SqliteDebateRepository,
) -> None:
  debate = make_debate().model_copy(update={'party_ids': ('ufs', 'mfc')})

  await repository.add(debate)

  stored = await repository.get('debate-1')
  assert stored is not None
  assert stored.party_ids == ('ufs', 'mfc')


async def test_rejects_unknown_party_without_partial_writes(
  repository: SqliteDebateRepository,
) -> None:
  debate = make_debate().model_copy(update={'party_ids': ('pfn', 'nope')})

  with pytest.raises(UnknownPartyError, match='nope'):
    await repository.add(debate)

  assert await repository.get('debate-1') is None


async def test_round_trips_the_truncated_flag(
  repository: SqliteDebateRepository,
) -> None:
  await repository.add(make_debate())
  cut = make_intervention(1, truncated=True)
  whole = make_intervention(2)

  await repository.append_intervention(cut)
  await repository.append_intervention(whole)

  assert await repository.list_interventions('debate-1') == [cut, whole]
  assert [i.truncated for i in [cut, whole]] == [True, False]


async def test_citations_live_in_their_table_and_keep_order(
  repository: SqliteDebateRepository, conn: aiosqlite.Connection
) -> None:
  await repository.add(make_debate())
  second = Citation(
    document_id='doc-2',
    chunk_id='doc-2:0003',
    filename='ufs.md',
    excerpt='Alquiler social',
  )
  grounded = make_intervention(
    1,
    citations=(*make_intervention(1).citations, second),
    evidence_status=EvidenceStatus.SUPPORTED,
    invalid_citation_markers=('[F9]',),
  )

  await repository.append_intervention(grounded)

  assert await repository.list_interventions('debate-1') == [grounded]
  async with conn.execute(
    'SELECT citations, evidence_status, invalid_citation_markers'
    ' FROM interventions'
  ) as cursor:
    assert await cursor.fetchone() == ('[]', 'supported', '["[F9]"]')
  async with conn.execute(
    'SELECT position, chunk_id FROM intervention_citations ORDER BY position'
  ) as cursor:
    rows = [tuple(row) for row in await cursor.fetchall()]
  assert rows == [(0, 'doc-1:0000'), (1, 'doc-2:0003')]


async def test_simulation_intervention_has_no_evidence_status(
  repository: SqliteDebateRepository,
) -> None:
  await repository.add(make_debate())
  plain = make_intervention(1, citations=())

  await repository.append_intervention(plain)

  [stored] = await repository.list_interventions('debate-1')
  assert stored.evidence_status is None
  assert stored.invalid_citation_markers == ()
  assert stored.citations == ()


async def test_reads_legacy_json_citations_when_the_table_has_none(
  repository: SqliteDebateRepository, conn: aiosqlite.Connection
) -> None:
  await repository.add(make_debate())
  legacy = make_intervention(1)
  await repository.append_intervention(make_intervention(1, citations=()))
  await conn.execute(
    'UPDATE interventions SET citations = ? WHERE id = ?',
    (
      '[{"document_id": "doc-1", "chunk_id": "doc-1:0000",'
      ' "filename": "pfn.pdf", "page": 12, "section": "Vivienda",'
      ' "excerpt": "Parque público"}]',
      legacy.id,
    ),
  )
  await conn.commit()

  [stored] = await repository.list_interventions('debate-1')
  assert stored.citations == legacy.citations


async def test_failed_citation_insert_rolls_back_the_intervention(
  repository: SqliteDebateRepository, conn: aiosqlite.Connection
) -> None:
  await repository.add(make_debate())
  await conn.execute(
    'CREATE TRIGGER no_citations BEFORE INSERT ON intervention_citations'
    " BEGIN SELECT RAISE(ABORT, 'boom'); END"
  )
  await conn.commit()

  # A trigger abort surfaces as a constraint error.
  with pytest.raises((aiosqlite.Error, DuplicateInterventionError)):
    await repository.append_intervention(make_intervention(1))

  assert await repository.list_interventions('debate-1') == []
