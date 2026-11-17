from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from agora.debate.errors import DebateNotFoundError, DuplicateInterventionError
from agora.debate.models import (
  Debate,
  DebateConfig,
  DebateStatus,
  Intervention,
  InterventionKind,
)
from agora.debate.ports import DebateRepository
from agora.knowledge.models import Citation
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository


@pytest.fixture
async def repository(tmp_path: Path) -> AsyncIterator[SqliteDebateRepository]:
  conn = await open_database(tmp_path / 'agora.db')
  await apply_migrations(conn)
  try:
    yield SqliteDebateRepository(conn)
  finally:
    await conn.close()


def make_debate() -> Debate:
  return Debate(
    id='debate-1',
    topic='Política de vivienda',
    party_ids=('psoe', 'pp', 'vox'),
    config=DebateConfig(rounds=2, max_cost_eur=Decimal('0.123456789')),
    created_at=datetime(2026, 6, 1, 10, 30, 15, 123456, tzinfo=UTC),
  )


def make_intervention(sequence: int, **overrides: object) -> Intervention:
  data: dict[str, object] = {
    'id': f'i-{sequence}',
    'debate_id': 'debate-1',
    'round_number': 1,
    'sequence': sequence,
    'speaker_id': 'psoe',
    'kind': InterventionKind.REPLY,
    'content': f'Intervención {sequence}',
    'addressed_to': ('pp',),
    'citations': (
      Citation(
        document_id='doc-1',
        source_path='programas/psoe.pdf',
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
