"""`GET /api/analytics` and `GET /api/debates/{id}/analytics`: usage and
cost analytics computed from persisted records only."""

import asyncio
import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import aiosqlite
import pytest
from fastapi.testclient import TestClient

import agora.api.app as app_module
from agora.api.app import create_app
from agora.billing.budget import BudgetGuard, WordTokenCounter
from agora.billing.metered import BUDGET_HOLD_METADATA, MeteredLLMClient
from agora.billing.models import AccountingStatus, CostRecord, TokenUsage
from agora.billing.pricing import ModelPrice
from agora.config import Settings
from agora.debate.models import Debate, Intervention, InterventionKind
from agora.debate.repetition import RepetitionFlag
from agora.debate.summaries import MemorySummaryRecord, SummaryStatus
from agora.knowledge.models import RetrievalLogEntry
from agora.llm.fake import FakeLLM
from agora.llm.ports import ChatMessage, LLMRequest, LLMResponse, StreamEvent
from agora.observability import TraceEvent, TraceKind
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.memory_summary_repository import (
  SqliteMemorySummaryRepository,
)
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.repetition_flag_repository import (
  SqliteRepetitionFlagRepository,
)
from agora.persistence.sqlite.retrieval_log_repository import (
  SqliteRetrievalLogRepository,
)
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.persistence.sqlite.transaction import transaction
from agora.personas.seed import seed_personas
from tests.api.helpers import PARTY_IDS

T0 = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
A, B = PARTY_IDS[0], PARTY_IDS[1]
PARTY_MODEL = 'openai/gpt-test'
SYSTEM_MODEL = 'anthropic/claude-test'


def cost(
  agent_id: str,
  purpose: str,
  eur: str,
  *,
  debate_id: str = 'd1',
  round_number: int = 1,
  status: AccountingStatus = 'actual',
  tokens: tuple[int, int] = (100, 20),
  latency: int | None = None,
  model: str = PARTY_MODEL,
  call_id: str | None = None,
) -> CostRecord:
  return CostRecord(
    debate_id=debate_id,
    agent_id=agent_id,
    round_number=round_number,
    model=model,
    usage=TokenUsage(prompt_tokens=tokens[0], completion_tokens=tokens[1]),
    cost_eur=Decimal(eur),
    purpose=purpose,
    pricing_source='fake',
    accounting_status=status,
    latency_ms=latency,
    call_id=call_id or uuid4().hex,
  )


async def _open(settings: Settings) -> aiosqlite.Connection:
  conn = await open_database(settings.database_path)
  await apply_migrations(conn)
  await seed_personas(SqlitePersonaRepository(conn))
  return conn


async def _debate(
  conn: aiosqlite.Connection,
  debate_id: str,
  status: str,
  rounds: list[tuple[int, int | None]],
) -> None:
  await SqliteDebateRepository(conn).add(
    Debate(id=debate_id, topic='Tema', party_ids=(A, B))
  )
  await conn.execute(
    'UPDATE debates SET status = ? WHERE id = ?', (status, debate_id)
  )
  await conn.commit()
  repo = SqliteRoundRepository(conn)
  for number, (start, end) in enumerate(rounds, start=1):
    await repo.start_round(
      debate_id, number, started_at=T0 + timedelta(minutes=start)
    )
    if end is not None:
      await repo.complete_round(
        debate_id, number, ended_at=T0 + timedelta(minutes=end)
      )


async def seed_ledger(settings: Settings) -> None:
  conn = await _open(settings)
  try:
    # d1 stopped (D2), two rounds: 10:00-10:10 and 10:10-10:25.
    await _debate(conn, 'd1', 'stopped', [(0, 10), (10, 25)])
    # d2 legacy `finished`, one round of 5 minutes.
    await _debate(conn, 'd2', 'finished', [(60, 65)])
    # d3 paused with its round open: not completed.
    await _debate(conn, 'd3', 'paused', [(120, None)])
    # d4 stopped before any round: completed, no duration.
    await _debate(conn, 'd4', 'stopped', [])
    costs = SqliteCostRepository(conn)
    await costs.add(cost(A, 'intervention', '0.0010', latency=300))
    await costs.add(
      cost(A, 'intervention', '0.0020', round_number=2, latency=100)
    )
    # Written `pending` (the worst case), then closed `incomplete` in
    # place: one call, counted once, with its settled estimate.
    pending = cost(
      B, 'intervention', '0.0040', status='pending', call_id='b' * 32
    )
    await costs.save(pending)
    await costs.save(
      cost(
        B,
        'intervention',
        '0.0005',
        status='incomplete',
        tokens=(50, 10),
        call_id='b' * 32,
      )
    )
    await costs.add(
      cost(
        'coordinator',
        'coordination',
        '0.0001',
        latency=50,
        model=SYSTEM_MODEL,
      )
    )
    await costs.add(
      cost('summarizer', 'summary', '0.0003', status='estimated').model_copy(
        update={'model': SYSTEM_MODEL}
      )
    )
    await costs.add(
      cost('fact_checker', 'claim_extraction', '0.0004', model=SYSTEM_MODEL)
    )
    await costs.add(
      cost('fact_checker', 'fact_check', '0.0006', model=SYSTEM_MODEL)
    )
    await costs.add(cost(A, 'intervention', '0.0010', debate_id='d2'))
    await costs.add(cost(B, 'intervention', '0.0100', debate_id='d3'))
  finally:
    await conn.close()


def _client(tmp_path: Path) -> tuple[Settings, TestClient]:
  settings = Settings(_env_file=None, data_dir=tmp_path / 'data')
  return settings, TestClient(create_app(settings))


def test_global_analytics_aggregate_costs_tokens_and_debates(
  tmp_path: Path,
) -> None:
  settings, client = _client(tmp_path)
  asyncio.run(seed_ledger(settings))

  with client:
    body = client.get('/api/analytics').json()

  usage = body['usage']
  assert Decimal(usage['cost_eur']) == Decimal('0.0159')
  assert usage['calls'] == 9
  assert usage['reported_calls'] == 7
  assert usage['calls_without_reported_usage'] == 2
  assert Decimal(usage['reported_cost_eur']) == Decimal('0.0151')
  assert Decimal(usage['estimated_cost_eur']) == Decimal('0.0008')
  assert usage['reported_input_tokens'] == 700
  assert usage['reported_output_tokens'] == 140
  assert usage['estimated_input_tokens'] == 150
  assert usage['estimated_output_tokens'] == 30
  assert usage['failed_or_cancelled_calls'] == 1
  assert usage['pending_calls'] == 0

  assert body['debates'] == 4
  assert body['completed_debates'] == 3
  # (0.0049 + 0.0010 + 0) / 3 completed debates.
  assert Decimal(body['avg_cost_per_completed_debate_eur']) == (
    Decimal('0.0059') / 3
  ).quantize(Decimal('1e-8'))
  # d1 lasted 25 minutes, d2 5; d4 has no round.
  assert body['avg_duration_seconds'] == 900
  assert body['completed_debates_without_duration'] == 1

  models = {(m['provider'], m['model']): m for m in body['by_model']}
  assert Decimal(models[('openai', PARTY_MODEL)]['cost_eur']) == Decimal(
    '0.0145'
  )
  assert Decimal(models[('anthropic', SYSTEM_MODEL)]['cost_eur']) == Decimal(
    '0.0014'
  )
  roles = {r['role']: r for r in body['by_role']}
  assert set(roles) == {
    'intervention',
    'coordination',
    'summary',
    'claim_extraction',
    'fact_check',
  }
  assert Decimal(roles['intervention']['cost_eur']) == Decimal('0.0145')
  assert roles['intervention']['calls'] == 5
  assert {u['metric'] for u in body['unavailable']} >= {'provider_billed_cost'}


def test_debate_analytics_split_costs_by_party_role_and_round(
  tmp_path: Path,
) -> None:
  settings, client = _client(tmp_path)
  asyncio.run(seed_ledger(settings))

  with client:
    body = client.get('/api/debates/d1/analytics').json()
    missing = client.get('/api/debates/nope/analytics')

  assert missing.status_code == 404
  assert body['debate_id'] == 'd1'
  assert body['status'] == 'stopped'
  assert body['duration_seconds'] == 1500
  usage = body['usage']
  assert Decimal(usage['cost_eur']) == Decimal('0.0049')
  assert Decimal(usage['reported_cost_eur']) == Decimal('0.0041')
  assert Decimal(usage['estimated_cost_eur']) == Decimal('0.0008')
  assert usage['calls'] == 7
  assert usage['avg_latency_ms'] == 150
  assert usage['failed_or_cancelled_calls'] == 1

  parties = {p['party_id']: p for p in body['by_party']}
  assert set(parties) == {A, B}
  assert Decimal(parties[A]['cost_eur']) == Decimal('0.0030')
  assert parties[A]['calls'] == 2
  # B's only call never reported usage: no reported figure is invented.
  assert parties[B]['reported_calls'] == 0
  assert parties[B]['reported_cost_eur'] is None
  assert parties[B]['reported_input_tokens'] is None
  assert parties[B]['calls_without_reported_usage'] == 1
  assert Decimal(parties[B]['estimated_cost_eur']) == Decimal('0.0005')

  roles = {r['role']: Decimal(r['cost_eur']) for r in body['by_role']}
  assert roles == {
    'intervention': Decimal('0.0035'),
    'coordination': Decimal('0.0001'),
    'summary': Decimal('0.0003'),
    'claim_extraction': Decimal('0.0004'),
    'fact_check': Decimal('0.0006'),
  }
  rounds = {r['round_number']: Decimal(r['cost_eur']) for r in body['by_round']}
  assert rounds == {1: Decimal('0.0029'), 2: Decimal('0.0020')}


def test_open_debate_has_no_duration(tmp_path: Path) -> None:
  settings, client = _client(tmp_path)
  asyncio.run(seed_ledger(settings))

  with client:
    body = client.get('/api/debates/d3/analytics').json()

  assert body['duration_seconds'] is None
  assert body['usage']['calls'] == 1


# The metered client's real accounting: holds, settled rows, failures.

PRICE = ModelPrice(
  input_usd_per_token=Decimal('0.0001'),
  output_usd_per_token=Decimal('0.0002'),
  source='settings',
)


class _Pricing:
  def price_for(self, model: str) -> ModelPrice | None:
    return PRICE


def _request(**metadata: str) -> LLMRequest:
  return LLMRequest(
    messages=(ChatMessage(role='user', content='uno dos tres cuatro'),),
    max_tokens=10,
    metadata={
      'debate_id': 'm1',
      'agent_id': A,
      'purpose': 'intervention',
      'round_number': '1',
      **metadata,
    },
  )


async def seed_metered(settings: Settings) -> Decimal:
  conn = await _open(settings)
  try:
    await _debate(conn, 'm1', 'stopped', [(0, 1)])
    budget = BudgetGuard(Decimal('1'))

    def client(inner: Any) -> MeteredLLMClient:
      return MeteredLLMClient(
        inner,
        pricing=_Pricing(),
        costs=SqliteCostRepository(conn),
        budget=budget,
        default_model='fake/debate',
        fx_usd_to_eur=Decimal('0.5'),
        token_counter=WordTokenCounter(Decimal('1')),
      )

    # An aggregate hold claimed by the call: never a second row.
    budget.reserve_batch({'h1': client(FakeLLM()).estimate(_request())})
    await client(FakeLLM(['uno dos'])).complete(
      _request(**{BUDGET_HOLD_METADATA: 'h1'})
    )
    await client(FakeLLM(['uno dos'], report_usage=False)).complete(_request())
    with pytest.raises(RuntimeError):
      await client(FakeLLM([])).complete(_request())
    return budget.spent
  finally:
    await conn.close()


def test_metered_ledger_is_counted_once_per_call(tmp_path: Path) -> None:
  settings, client = _client(tmp_path)
  spent = asyncio.run(seed_metered(settings))

  with client:
    usage = client.get('/api/debates/m1/analytics').json()['usage']

  assert usage['calls'] == 3
  assert usage['reported_calls'] == 1
  assert usage['calls_without_reported_usage'] == 2
  assert usage['failed_or_cancelled_calls'] == 1
  assert usage['pending_calls'] == 0
  # The ledger matches the budget guard's settled spend exactly.
  assert Decimal(usage['cost_eur']) == spent


# Retrieval and coordination metrics.


def _trace(kind: TraceKind, minute: int, **fields: Any) -> TraceEvent:
  return TraceEvent(
    debate_id='d1',
    kind=kind,
    ts=T0 + timedelta(minutes=minute),
    round_number=1,
    **fields,
  )


async def seed_dynamics(settings: Settings) -> None:
  conn = await _open(settings)
  try:
    await _debate(conn, 'd1', 'stopped', [(0, 10)])
    debates = SqliteDebateRepository(conn)
    for sequence, speaker in enumerate((A, B, A), start=1):
      turn = Intervention(
        id=f't{sequence}',
        debate_id='d1',
        round_number=1,
        sequence=sequence,
        speaker_id=speaker,
        kind=InterventionKind.OPENING,
        content='Una intervención.',
      )
      async with transaction(conn):
        await debates.insert_intervention(turn)
    logs = SqliteRetrievalLogRepository(conn)
    for results, latency in ((3, 10.0), (0, 30.0)):
      await logs.append(
        RetrievalLogEntry(
          debate_id='d1',
          round_number=1,
          agent_id=A,
          query_sha256=hashlib.sha256(str(results).encode()).hexdigest(),
          query_length=10,
          result_count=results,
          latency_ms=latency,
        )
      )
    await SqliteRepetitionFlagRepository(conn).add(
      RepetitionFlag(
        debate_id='d1',
        intervention_id='t3',
        speaker_id=A,
        kind='exact',
        reason='exact repeat of #1',
      )
    )
    summaries = SqliteMemorySummaryRepository(conn)
    await summaries.add(MemorySummaryRecord(debate_id='d1', version=1))
    await summaries.add(
      MemorySummaryRecord(
        debate_id='d1',
        version=2,
        status=SummaryStatus.REJECTED,
        reason='invalid',
      )
    )
    traces = SqliteTraceRepository(conn)
    await traces.append(_trace('retrieval', 1, payload={'cache_hit': True}))
    await traces.append(_trace('retrieval', 2, payload={'cache_hit': False}))
    await traces.append(
      _trace(
        'verification',
        3,
        payload={'claims_verified': 4, 'verification_cache_hits': 1},
      )
    )
    selections = (
      {'llm_called': False, 'llm_used': False},
      {'llm_called': False, 'llm_used': False},
      {'llm_called': True, 'llm_used': False},
      {'llm_called': True, 'llm_used': True},
    )
    for minute, payload in enumerate(selections, start=4):
      await traces.append(_trace('speaker_selected', minute, payload=payload))
  finally:
    await conn.close()


def test_debate_analytics_report_retrieval_and_coordination(
  tmp_path: Path,
) -> None:
  settings, client = _client(tmp_path)
  asyncio.run(seed_dynamics(settings))

  with client:
    body = client.get('/api/debates/d1/analytics').json()

  retrieval = body['retrieval']
  assert retrieval['queries'] == 2
  assert retrieval['avg_latency_ms'] == 20
  assert retrieval['passages_retrieved'] == 3
  assert retrieval['queries_without_results'] == 1
  assert retrieval['cache_lookups'] == 2
  assert retrieval['cache_hits'] == 1
  assert retrieval['cache_hit_rate'] == 0.5
  verification = body['verification']
  assert verification['verdicts'] == 4
  assert verification['cache_hits'] == 1
  assert verification['cache_hit_rate'] == 0.25
  coordination = body['coordination']
  assert coordination['deterministic_selections'] == 3
  assert coordination['llm_assisted_selections'] == 1
  assert coordination['llm_fallbacks'] == 1
  assert coordination['repetition_events'] == 1
  assert coordination['repetition_by_kind'] == {'exact': 1}
  assert coordination['summaries_valid'] == 1
  assert coordination['summaries_rejected'] == 1
  assert coordination['interventions'] == 3
  assert coordination['interventions_per_summary'] == 3


def test_empty_debate_reports_rates_as_null(tmp_path: Path) -> None:
  settings, client = _client(tmp_path)
  asyncio.run(seed_ledger(settings))

  with client:
    body = client.get('/api/debates/d4/analytics').json()

  assert body['usage']['calls'] == 0
  assert body['usage']['reported_cost_eur'] is None
  assert body['usage']['avg_latency_ms'] is None
  assert body['retrieval']['cache_hit_rate'] is None
  assert body['retrieval']['avg_latency_ms'] is None
  assert body['verification']['cache_hit_rate'] is None
  assert body['coordination']['interventions_per_summary'] is None
  metrics = {u['metric'] for u in body['unavailable']}
  assert {'provider_billed_cost', 'failed_vs_cancelled_split'} <= metrics


class _SpyLLM:
  calls = 0

  async def complete(self, request: LLMRequest) -> LLMResponse:
    _SpyLLM.calls += 1
    raise AssertionError('analytics must not call the LLM')

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    _SpyLLM.calls += 1
    raise AssertionError('analytics must not call the LLM')
    yield  # pragma: no cover


def test_analytics_never_call_the_llm_nor_write_costs(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
  monkeypatch.setattr(app_module, 'build_inner_llm', lambda s: _SpyLLM())
  settings, client = _client(tmp_path)
  asyncio.run(seed_ledger(settings))

  with client:
    first = client.get('/api/analytics').json()
    client.get('/api/debates/d1/analytics')
    again = client.get('/api/analytics').json()

  assert _SpyLLM.calls == 0
  assert again['usage'] == first['usage']


# External search requests (purpose `search`) are not LLM calls.


async def seed_searches(settings: Settings) -> None:
  await seed_ledger(settings)
  conn = await open_database(settings.database_path)
  try:
    costs = SqliteCostRepository(conn)
    await costs.add(
      cost(A, 'search', '0.0045', tokens=(0, 0), model='fake/search')
    )
    await costs.add(
      cost(
        'fact_checker',
        'search',
        '0.0045',
        tokens=(0, 0),
        model='fake/search',
        status='incomplete',
      )
    )
  finally:
    await conn.close()


def test_search_costs_are_kept_apart_from_llm_usage(tmp_path: Path) -> None:
  settings, client = _client(tmp_path)
  asyncio.run(seed_searches(settings))

  with client:
    body = client.get('/api/debates/d1/analytics').json()
    overall = client.get('/api/analytics').json()

  # LLM usage is unchanged by the two search requests.
  usage = body['usage']
  assert usage['calls'] == 7
  assert Decimal(usage['cost_eur']) == Decimal('0.0049')
  assert usage['failed_or_cancelled_calls'] == 1
  search = body['search']
  assert search == {
    'requests': 2,
    'failed_or_cancelled_requests': 1,
    'pending_requests': 0,
    'cost_eur': '0.009',
    'by_provider': [{'provider': 'fake', 'requests': 2, 'cost_eur': '0.009'}],
  }
  assert Decimal(body['total_cost_eur']) == Decimal('0.0139')
  roles = {r['role']: r for r in body['by_role']}
  assert Decimal(roles['search']['cost_eur']) == Decimal('0.009')
  assert roles['search']['calls'] == 2
  assert {p['party_id'] for p in body['by_party']} == {A, B}
  assert Decimal(
    {p['party_id']: p for p in body['by_party']}[A]['cost_eur']
  ) == Decimal('0.0030')
  rounds = {r['round_number']: Decimal(r['cost_eur']) for r in body['by_round']}
  assert rounds == {1: Decimal('0.0029'), 2: Decimal('0.0020')}

  assert overall['usage']['calls'] == 9
  assert {m['model'] for m in overall['by_model']} == {
    PARTY_MODEL,
    SYSTEM_MODEL,
  }
  assert overall['search']['requests'] == 2
  assert Decimal(overall['total_cost_eur']) == Decimal('0.0249')
