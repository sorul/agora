import asyncio
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.billing.models import CostRecord, TokenUsage
from agora.config import Settings
from agora.debate.models import Debate, DebateConfig, DebateStatus
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.personas.seed import seed_fictional_personas
from tests.api.helpers import PARTY_IDS


async def leave_a_crashed_debate(settings: Settings) -> None:
  """The state an unexpected termination leaves behind mid-intervention."""
  conn = await open_database(settings.database_path)
  try:
    await apply_migrations(conn)
    await seed_fictional_personas(SqlitePersonaRepository(conn))
    debates = SqliteDebateRepository(conn)
    await debates.add(
      Debate(
        id='crashed',
        topic='Tema',
        party_ids=tuple(PARTY_IDS[:2]),
        config=DebateConfig(rounds=1, max_words_per_intervention=20),
      )
    )
    await debates.update_status('crashed', DebateStatus.RUNNING)
    await SqliteRoundRepository(conn).start_round('crashed', 1)
    await SqliteCostRepository(conn).save(
      CostRecord(
        debate_id='crashed',
        agent_id=PARTY_IDS[0],
        round_number=1,
        model='fake/debate',
        usage=TokenUsage(prompt_tokens=10, completion_tokens=40),
        cost_eur=Decimal('0.002'),
        purpose='intervention',
        pricing_source='settings',
        accounting_status='pending',
      )
    )
  finally:
    await conn.close()


def test_startup_marks_crashed_debates_as_interrupted(tmp_path: Path) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path / 'data')
  asyncio.run(leave_a_crashed_debate(settings))

  with TestClient(create_app(settings)) as client:
    detail = client.get('/api/debates/crashed').json()
    with client.websocket_connect('/ws/debates/crashed') as ws:
      snapshot = ws.receive_json()
      ws.send_json({'type': 'start'})
      reply = ws.receive_json()

  assert detail['debate']['status'] == 'interrupted'
  assert detail['debate']['status_reason'] == 'server_crash'
  assert [r['status'] for r in detail['rounds']] == ['cancelled']
  costs = detail['costs']
  assert costs['total_eur'] == '0.002'
  assert costs['estimated_eur'] == '0.002'
  assert costs['actual_eur'] == '0'
  assert costs['has_incomplete'] is True
  assert snapshot['payload']['debate']['status'] == 'interrupted'
  # The reconciliation event was emitted before this client connected.
  assert snapshot['seq'] >= 1
  assert reply['type'] == 'error'
  assert reply['payload']['code'] == 'not_startable'
