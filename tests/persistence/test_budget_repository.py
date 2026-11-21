from datetime import UTC, datetime
from decimal import Decimal

import aiosqlite
import pytest

from agora.debate.budget import BudgetChange
from agora.debate.models import Debate, DebateConfig, DebateStatus
from agora.persistence.sqlite.budget_repository import SqliteBudgetRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from tests.persistence.conftest import DEFAULT_PARTIES, seed_parties

AT = datetime(2026, 6, 1, 10, 30, tzinfo=UTC)


@pytest.fixture
async def debates(conn: aiosqlite.Connection) -> SqliteDebateRepository:
  await seed_parties(conn, *DEFAULT_PARTIES)
  repository = SqliteDebateRepository(conn)
  await repository.add(
    Debate(
      id='d1',
      topic='Vivienda',
      party_ids=('mfc', 'pfn'),
      config=DebateConfig(max_cost_eur=Decimal('0.5')),
    )
  )
  return repository


def change(new: str, *, command_id: str | None = 'c-1') -> BudgetChange:
  return BudgetChange(
    debate_id='d1',
    previous_eur=Decimal('0.5'),
    new_eur=Decimal(new),
    committed_eur=Decimal('0.25'),
    command_id=command_id,
    created_at=AT,
  )


async def test_apply_updates_the_config_and_appends_history(
  conn: aiosqlite.Connection, debates: SqliteDebateRepository
) -> None:
  budgets = SqliteBudgetRepository(conn)

  assert await budgets.apply(change('2.5')) is True
  assert await budgets.apply(change('3.0001', command_id=None)) is True

  debate = await debates.get('d1')
  assert debate is not None
  assert debate.config.max_cost_eur == Decimal('3.0001')
  assert debate.config.max_words_per_intervention == 300
  assert await budgets.list_changes('d1') == [
    change('2.5'),
    change('3.0001', command_id=None),
  ]


@pytest.mark.parametrize(
  'status', [DebateStatus.FINISHED, DebateStatus.STOPPED, DebateStatus.FAILED]
)
async def test_apply_refuses_terminal_and_unknown_debates(
  conn: aiosqlite.Connection,
  debates: SqliteDebateRepository,
  status: DebateStatus,
) -> None:
  await debates.update_status('d1', DebateStatus.RUNNING)
  await debates.update_status('d1', status)
  budgets = SqliteBudgetRepository(conn)

  assert await budgets.apply(change('2')) is False
  unknown = change('2').model_copy(update={'debate_id': 'x'})
  assert await budgets.apply(unknown) is False
  assert await budgets.list_changes('d1') == []
  debate = await debates.get('d1')
  assert debate is not None
  assert debate.config.max_cost_eur == Decimal('0.5')
