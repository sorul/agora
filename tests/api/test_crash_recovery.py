import asyncio
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.billing.models import CostRecord, TokenUsage
from agora.config import Settings
from agora.debate.models import Debate, DebateConfig, DebateStatus
from agora.observability.trace import TraceEvent
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.personas.seed import seed_personas
from tests.api.helpers import PARTY_IDS


async def leave_a_crashed_debate(settings: Settings) -> None:
  """The state an unexpected termination leaves behind mid-intervention."""
  conn = await open_database(settings.database_path)
  try:
    await apply_migrations(conn)
    await seed_personas(SqlitePersonaRepository(conn))
    debates = SqliteDebateRepository(conn)
    await debates.add(
      Debate(
        id='crashed',
        topic='Tema',
        party_ids=tuple(PARTY_IDS[:2]),
        config=DebateConfig(max_words_per_intervention=20),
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


async def trace_events(settings: Settings, kind: str) -> list[TraceEvent]:
  conn = await open_database(settings.database_path)
  try:
    events = await SqliteTraceRepository(conn).list_for_debate('crashed')
  finally:
    await conn.close()
  return [e for e in events if e.kind == kind]


async def leave_a_pending_command(settings: Settings) -> None:
  """A `pause` the crash cut off before it settled."""
  conn = await open_database(settings.database_path)
  try:
    await conn.execute(
      'INSERT INTO moderator_commands (debate_id, command_id, type, payload,'
      ' status, observed_status, created_at, settled_at)'
      " VALUES ('crashed', 'p1', 'pause', '{}', 'pending', 'running', ?, ?)",
      ('2026-11-18T10:00:00+00:00', '2026-11-18T10:00:00+00:00'),
    )
    await conn.commit()
  finally:
    await conn.close()


def test_startup_traces_the_commands_it_settles_once(tmp_path: Path) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path / 'data')
  asyncio.run(leave_a_crashed_debate(settings))
  asyncio.run(leave_a_pending_command(settings))

  with (
    TestClient(create_app(settings)) as client,
    client.websocket_connect('/ws/debates/crashed') as ws,
  ):
    ws.receive_json()
    # A client retrying the cut-off command gets the stored outcome.
    ws.send_json({'type': 'pause', 'command_id': 'p1'})
    reply = ws.receive_json()
  # Restarting again settles nothing more.
  with TestClient(create_app(settings)):
    pass

  assert reply['payload']['code'] == 'command_interrupted'
  (event,) = asyncio.run(trace_events(settings, 'moderator_command'))
  assert event.agent_id == 'moderator'
  payload = dict(event.payload)
  assert payload['command_id'] == 'p1'
  assert payload['type'] == 'pause'
  assert payload['outcome'] == 'rejected'
  assert payload['code'] == 'command_interrupted'
  assert payload['recovered'] is True
