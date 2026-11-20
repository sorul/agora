import sqlite3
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


async def test_save_updates_the_row_of_the_same_call(
  costs: SqliteCostRepository,
) -> None:
  pending = make_record(
    'pfn', '0.5', call_id='call-1', accounting_status='pending'
  )
  await costs.save(pending)
  final = make_record(
    'pfn',
    '0.2',
    call_id='call-1',
    accounting_status='incomplete',
    usage=TokenUsage(prompt_tokens=10, completion_tokens=3),
  )

  await costs.save(final)

  assert await costs.list_for_debate('debate-1') == [final]
  assert final.estimated is True
  assert await costs.total_for_debate('debate-1') == Decimal('0.2')


async def test_add_rejects_a_duplicate_call_id(
  costs: SqliteCostRepository,
) -> None:
  await costs.add(make_record('pfn', '0.1', call_id='call-1'))

  with pytest.raises(sqlite3.IntegrityError):
    await costs.add(make_record('pfn', '0.1', call_id='call-1'))


async def test_totals_by_status_include_every_status(
  costs: SqliteCostRepository,
) -> None:
  for status, cost in (
    ('actual', '0.1'),
    ('estimated', '0.2'),
    ('incomplete', '0.03'),
    ('pending', '0'),
    ('actual', '0.1'),
  ):
    await costs.save(make_record('pfn', cost, accounting_status=status))

  assert await costs.totals_by_status('debate-1') == {
    'actual': Decimal('0.2'),
    'estimated': Decimal('0.2'),
    'incomplete': Decimal('0.03'),
    'pending': Decimal('0'),
  }
  # Budget totals count every status, incomplete and pending included.
  assert await costs.total_for_debate('debate-1') == Decimal('0.43')


def test_legacy_estimated_flag_maps_to_a_status() -> None:
  assert make_record('pfn', '1', estimated=True).accounting_status == (
    'estimated'
  )
  assert make_record('pfn', '1').accounting_status == 'actual'
  assert make_record('pfn', '1', accounting_status='pending').estimated


async def test_round_trips_latency(costs: SqliteCostRepository) -> None:
  timed = make_record('pfn', '0.1', latency_ms=1234)
  untimed = make_record('ufs', '0.2')

  await costs.add(timed)
  await costs.add(untimed)

  assert await costs.list_for_debate('debate-1') == [timed, untimed]


async def test_usage_stats_aggregate_per_agent_and_purpose(
  costs: SqliteCostRepository,
) -> None:
  await costs.add(make_record('pfn', '0.1', latency_ms=100))
  await costs.add(
    make_record(
      'pfn',
      '0.2',
      latency_ms=300,
      usage=TokenUsage(prompt_tokens=5, completion_tokens=7),
    )
  )
  await costs.add(
    make_record(
      'fact_checker',
      '0.05',
      purpose='fact_check',
      accounting_status='incomplete',
    )
  )
  await costs.add(
    make_record('fact_checker', '0.01', purpose='claim_extraction')
  )

  stats = await costs.usage_stats('debate-1')

  assert [(s.agent_id, s.purpose) for s in stats] == [
    ('fact_checker', 'claim_extraction'),
    ('fact_checker', 'fact_check'),
    ('pfn', 'intervention'),
  ]
  extraction, check, speaker = stats
  assert speaker.calls == 2
  assert speaker.prompt_tokens == 15
  assert speaker.completion_tokens == 27
  assert speaker.cost_eur == Decimal('0.3')
  assert speaker.avg_latency_ms == 200.0
  assert speaker.incomplete_calls == 0
  assert speaker.system_agent is False
  assert check.system_agent is True
  assert check.incomplete_calls == 1
  assert check.avg_latency_ms is None
  assert extraction.cost_eur == Decimal('0.01')
  assert await costs.usage_stats('other') == []
