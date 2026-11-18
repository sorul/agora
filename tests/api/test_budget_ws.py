"""`set_budget` over the debate WebSocket (acks, events, snapshot)."""

import sqlite3
from typing import Any

from fastapi.testclient import TestClient

from agora.billing.models import format_eur
from agora.config import Settings
from tests.api.helpers import create_debate, read_until
from tests.api.test_moderator_commands import is_ack, read_ack, stored_commands


def budget(amount: Any, command_id: str) -> dict[str, Any]:
  return {
    'type': 'set_budget',
    'command_id': command_id,
    'payload': {'max_cost_eur': amount},
  }


def add_cost(settings: Settings, debate_id: str, amount: str) -> None:
  with sqlite3.connect(settings.database_path) as conn:
    conn.execute(
      'INSERT INTO cost_records (debate_id, agent_id, round_number,'
      ' purpose, model, prompt_tokens, completion_tokens, cost_eur,'
      ' estimated, pricing_source, created_at, call_id, accounting_status)'
      " VALUES (?, 'x', 1, 'intervention', 'fake', 1, 1, ?, 1, 'settings',"
      " '2026-06-01T10:00:00+00:00', 'call-1', 'incomplete')",
      (debate_id, amount),
    )


def test_set_budget_is_acknowledged_announced_and_in_the_snapshot(
  client: TestClient, settings: Settings
) -> None:
  debate_id = create_debate(client)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(budget(4.25, 'b-1'))
    messages = read_until(ws, is_ack)
    if not any(m['type'] == 'budget.updated' for m in messages):
      messages += read_until(ws, lambda m: m['type'] == 'budget.updated')
    ws.send_json(budget(4.25, 'b-1'))
    replay = ws.receive_json()
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    snapshot = ws.receive_json()['payload']

  [event] = [m for m in messages if m['type'] == 'budget.updated']
  assert event['seq'] is not None
  assert event['payload']['max_cost_eur'] == '4.25'
  assert event['payload']['previous_eur'] == '1'
  ack = next(m for m in messages if is_ack(m))
  assert ack['type'] == 'command.accepted'
  assert ack['payload'] == {'command_id': 'b-1', 'type': 'set_budget'}
  assert replay == ack
  assert snapshot['debate']['status'] == 'created'
  assert snapshot['debate']['config']['max_cost_eur'] == '4.25'
  assert snapshot['costs']['max_cost_eur'] == '4.25'
  assert snapshot['costs']['remaining_eur'] == '4.25'
  assert snapshot['costs']['committed_eur'] == '0'
  assert snapshot['costs']['max_budget_cap_eur'] == format_eur(
    settings.max_budget_eur
  )
  [change] = snapshot['budget_changes']
  assert change['previous_eur'] == '1'
  assert change['new_eur'] == '4.25'
  assert change['committed_eur'] == '0'
  assert change['command_id'] == 'b-1'
  assert stored_commands(settings, debate_id) == [
    ('b-1', 'set_budget', 'accepted', None)
  ]
  detail = client.get(f'/api/debates/{debate_id}').json()
  assert detail['budget_changes'] == snapshot['budget_changes']


def test_set_budget_rejections(client: TestClient, settings: Settings) -> None:
  debate_id = create_debate(client)
  add_cost(settings, debate_id, '0.5')

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(budget(0.4, 'b-low'))
    low = read_ack(ws)
    ws.send_text(
      '{"type": "set_budget", "command_id": "b-nan",'
      ' "payload": {"max_cost_eur": NaN}}'
    )
    nan = read_ack(ws)
    ws.send_json(budget('5', 'b-str'))
    text = read_ack(ws)
    ws.send_json(budget(1000, 'b-cap'))
    cap = read_ack(ws)
    ws.send_json({'type': 'set_budget', 'payload': {'max_cost_eur': -1}})
    legacy = ws.receive_json()

  assert low['type'] == 'command.rejected'
  assert low['payload']['code'] == 'budget_below_committed'
  assert '0.5 €' in low['payload']['message']
  for rejected in (nan, text, cap):
    assert rejected['payload']['code'] == 'invalid_payload'
  assert 'finito' in nan['payload']['message']
  assert legacy['type'] == 'error'
  assert legacy['payload']['code'] == 'invalid_payload'
  detail = client.get(f'/api/debates/{debate_id}').json()
  assert detail['debate']['config']['max_cost_eur'] == '1'
  assert detail['costs']['committed_eur'] == '0.5'
  assert detail['costs']['remaining_eur'] == '0.5'
  assert detail['budget_changes'] == []
