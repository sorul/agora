"""`GET /api/debates/{id}/diagnostics` and repetition flags on the
debate detail."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.billing.models import CostRecord, TokenUsage
from agora.config import Settings
from agora.debate.models import Debate, Intervention, InterventionKind
from agora.debate.repetition import RepetitionFlag
from agora.observability import TraceEvent
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.repetition_flag_repository import (
  SqliteRepetitionFlagRepository,
)
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.persistence.sqlite.transaction import transaction
from agora.personas.seed import seed_personas
from tests.api.helpers import PARTY_IDS

T0 = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
SECRET_PROMPT = 'TEXTO-DEL-PROMPT-QUE-NUNCA-SE-EXPONE'
DECISIONS = 60


def cost(agent_id: str, purpose: str, eur: str, latency: int) -> CostRecord:
  return CostRecord(
    debate_id='d1',
    agent_id=agent_id,
    round_number=1,
    model='fake/model',
    usage=TokenUsage(prompt_tokens=100, completion_tokens=20),
    cost_eur=Decimal(eur),
    purpose=purpose,
    pricing_source='fake',
    latency_ms=latency,
  )


def trace(kind: str, minute: int, **fields: object) -> TraceEvent:
  return TraceEvent(
    debate_id='d1',
    kind=kind,  # type: ignore[arg-type]
    ts=T0 + timedelta(minutes=minute),
    **fields,  # type: ignore[arg-type]
  )


async def seed(settings: Settings) -> None:
  conn = await open_database(settings.database_path)
  try:
    await apply_migrations(conn)
    await seed_personas(SqlitePersonaRepository(conn))
    debates = SqliteDebateRepository(conn)
    await debates.add(
      Debate(id='d1', topic='Tema', party_ids=tuple(PARTY_IDS[:2]))
    )
    turn = Intervention(
      id='t1',
      debate_id='d1',
      round_number=1,
      sequence=1,
      speaker_id=PARTY_IDS[0],
      kind=InterventionKind.OPENING,
      content='Una intervención.',
    )
    async with transaction(conn):
      await debates.insert_intervention(turn)
    await SqliteRepetitionFlagRepository(conn).add(
      RepetitionFlag(
        debate_id='d1',
        intervention_id='t1',
        speaker_id=PARTY_IDS[0],
        kind='near_duplicate',
        ngram_score=0.7,
        reason='near duplicate of its intervention #0',
      )
    )
    costs = SqliteCostRepository(conn)
    await costs.add(cost(PARTY_IDS[0], 'intervention', '0.0012', 300))
    await costs.add(cost(PARTY_IDS[0], 'intervention', '0.0008', 100))
    await costs.add(cost('coordinator', 'coordination', '0.0001', 50))
    await conn.commit()
    traces = SqliteTraceRepository(conn)
    for minute in range(DECISIONS):
      await traces.append(
        trace(
          'speaker_selected',
          minute,
          round_number=1,
          agent_id=PARTY_IDS[minute % 2],
          payload={
            'sequence': minute,
            'reason': 'balance_llm' if minute == DECISIONS - 1 else 'balance',
            'rule': 'balance',
            'deferred': ['pending_reply'],
            'eligible': PARTY_IDS[:2],
            'ambiguity': {'candidates': PARTY_IDS[:2], 'signals': ['topic']},
            'llm_called': True,
            'llm_used': minute == DECISIONS - 1,
            'fallback_reason': None
            if minute == DECISIONS - 1
            else 'llm_failed:timeout',
            'note': 'Réplica pendiente.',
            'prompt': SECRET_PROMPT,
          },
        )
      )
    await traces.append(
      trace(
        'repetition',
        100,
        intervention_id='t1',
        agent_id=PARTY_IDS[0],
        payload={'kind': 'exact', 'reason': 'exact repeat of #0'},
      )
    )
    await traces.append(
      trace('budget_paused', 101, payload={'reason': 'budget_exhausted'})
    )
    await traces.append(
      trace('retrieval', 102, payload={'cache_hit': True, 'q': SECRET_PROMPT})
    )
  finally:
    await conn.close()


def test_diagnostics_report_usage_decisions_and_warnings(
  tmp_path: Path,
) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path / 'data')
  asyncio.run(seed(settings))

  with TestClient(create_app(settings)) as client:
    response = client.get('/api/debates/d1/diagnostics')
    missing = client.get('/api/debates/nope/diagnostics')

  assert missing.status_code == 404
  assert response.status_code == 200
  body = response.json()
  assert body['debate_id'] == 'd1'
  usage = {(u['agent_id'], u['purpose']): u for u in body['usage']}
  speaker = usage[(PARTY_IDS[0], 'intervention')]
  assert speaker['calls'] == 2
  assert speaker['prompt_tokens'] == 200
  assert speaker['completion_tokens'] == 40
  assert Decimal(speaker['cost_eur']) == Decimal('0.0020')
  assert speaker['avg_latency_ms'] == 200
  assert speaker['system_agent'] is False
  assert usage[('coordinator', 'coordination')]['system_agent'] is True
  purposes = {p['purpose']: p for p in body['by_purpose']}
  assert set(purposes) == {'intervention', 'coordination'}
  assert Decimal(body['total']['cost_eur']) == Decimal('0.0021')
  assert body['total']['calls'] == 3
  assert body['caches']['retrieval_searches'] == 1
  assert body['caches']['retrieval_cache_hits'] == 1

  decisions = body['decisions']
  assert len(decisions) == body['limit'] == 50
  last = decisions[-1]
  assert last['selected'] == PARTY_IDS[(DECISIONS - 1) % 2]
  assert last['reason'] == 'balance_llm'
  assert last['llm_used'] is True
  assert last['fallback_reason'] is None
  assert last['eligible'] == PARTY_IDS[:2]
  assert last['ambiguity_signals'] == ['topic']
  assert last['note'] == 'Réplica pendiente.'
  assert decisions[0]['sequence'] == DECISIONS - 50

  warnings = body['warnings']
  assert len(warnings) == 50
  assert [w['kind'] for w in warnings[-2:]] == ['repetition', 'budget_paused']
  assert warnings[-2]['detail'] == 'exact'
  assert warnings[-2]['intervention_id'] == 't1'
  assert warnings[-1]['reason'] == 'budget_exhausted'
  assert warnings[0]['kind'] == 'coordinator_fallback'
  assert warnings[0]['reason'] == 'llm_failed:timeout'
  assert SECRET_PROMPT not in json.dumps(body)


def test_debate_detail_lists_repetition_flags(tmp_path: Path) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path / 'data')
  asyncio.run(seed(settings))

  with TestClient(create_app(settings)) as client:
    body = client.get('/api/debates/d1').json()

  [turn] = body['interventions']
  [flag] = turn['repetition_flags']
  assert flag['kind'] == 'near_duplicate'
  assert flag['speaker_id'] == PARTY_IDS[0]
  assert flag['reason'] == 'near duplicate of its intervention #0'
  assert 'debate_id' not in flag
