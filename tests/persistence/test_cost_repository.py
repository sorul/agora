from decimal import Decimal

import aiosqlite
import pytest

from agora.billing.models import CostRecord, TokenUsage
from agora.billing.ports import CostRepository
from agora.debate.errors import DebateNotFoundError
from agora.debate.models import Debate
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from tests.persistence.conftest import DEFAULT_PARTIES, seed_parties


def make_record(agent_id: str, cost: str, **overrides: object) -> CostRecord:
  data: dict[str, object] = {
    'debate_id': 'debate-1',
    'agent_id': agent_id,
    'round_number': 1,
    'model': 'fake/debate',
    'usage': TokenUsage(prompt_tokens=10, completion_tokens=20),
    'cost_eur': Decimal(cost),
    'purpose': 'intervention',
    'pricing_source': 'settings',
  }
  data.update(overrides)
  return CostRecord.model_validate(data)


@pytest.fixture
async def costs(conn: aiosqlite.Connection) -> SqliteCostRepository:
  await seed_parties(conn, *DEFAULT_PARTIES)
  await SqliteDebateRepository(conn).add(
    Debate(id='debate-1', topic='Vivienda', party_ids=('pfn', 'ufs'))
  )
  return SqliteCostRepository(conn)


def test_implements_port(costs: SqliteCostRepository) -> None:
  port: CostRepository = costs

  assert port is costs


async def test_round_trips_records_in_insertion_order(
  costs: SqliteCostRepository,
) -> None:
  first = make_record('pfn', '0.000000123456789', intervention_id='i-1')
  second = make_record(
    'ufs', '0.5', estimated=True, pricing_source='litellm', round_number=2
  )

  await costs.add(first)
  await costs.add(second)

  assert await costs.list_for_debate('debate-1') == [first, second]
  assert await costs.list_for_debate('other') == []


async def test_totals_are_exact_decimals(costs: SqliteCostRepository) -> None:
  for agent_id, cost in (('pfn', '0.1'), ('ufs', '0.2'), ('pfn', '0.0001')):
    await costs.add(make_record(agent_id, cost))

  assert await costs.total_for_debate('debate-1') == Decimal('0.3001')
  assert await costs.totals_by_agent('debate-1') == {
    'pfn': Decimal('0.1001'),
    'ufs': Decimal('0.2'),
  }
  assert await costs.total_for_debate('other') == Decimal('0')
  assert await costs.totals_by_agent('other') == {}


async def test_record_requires_debate(costs: SqliteCostRepository) -> None:
  with pytest.raises(DebateNotFoundError):
    await costs.add(make_record('pfn', '0.1', debate_id='missing'))
