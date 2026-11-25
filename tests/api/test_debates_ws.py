from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import create_debate, is_final_status, read_until

ENVELOPE = {'type', 'debate_id', 'intervention_id', 'seq', 'payload'}


def test_start_streams_events_in_order_until_finished(
  client: TestClient,
) -> None:
  debate_id = create_debate(client)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    snapshot = ws.receive_json()
    ws.send_json({'type': 'start'})
    messages = read_until(ws, is_final_status)

  assert snapshot['type'] == 'debate.snapshot'
  assert snapshot['payload']['debate']['status'] == 'created'
  assert snapshot['payload']['interventions'] == []
  assert snapshot['payload']['live_intervention'] is None
  assert all(set(m) == ENVELOPE for m in [snapshot, *messages])
  seqs = [m['seq'] for m in messages]
  assert seqs == sorted(set(seqs))
  assert seqs[0] > snapshot['seq']
  types = [m['type'] for m in messages]
  assert types[0] == 'debate.status'
  assert messages[0]['payload']['status'] == 'running'
  assert 'intervention.token' in types
  assert 'cost.updated' in types
  cost = next(m for m in messages if m['type'] == 'cost.updated')
  assert {'actual_eur', 'estimated_eur', 'has_incomplete'} <= set(
    cost['payload']
  )
  assert messages[-1]['payload']['status'] == 'stopped'
  completed = [m for m in messages if m['type'] == 'intervention.completed']
  started = [m for m in messages if m['type'] == 'intervention.started']
  assert len(completed) == len(started) >= 3
  for start, end in zip(started, completed, strict=True):
    tokens = [
      m['payload']['text']
      for m in messages
      if m['type'] == 'intervention.token'
      and m['intervention_id'] == start['intervention_id']
    ]
    assert ''.join(tokens) == end['payload']['intervention']['content']


@pytest.fixture
def slow_client(tmp_path: Path) -> Any:
  settings = Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    fake_stream_delay_seconds=0.01,
    # Debates need an indexed document; never load a real model.
    embedding_backend='hashing',
  )
  with TestClient(create_app(settings)) as test_client:
    yield test_client


def test_stop_cancels_the_debate(slow_client: TestClient) -> None:
  debate_id = create_debate(slow_client, max_words_per_intervention=60)

  with slow_client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start'})
    read_until(ws, lambda m: m['type'] == 'intervention.token')
    ws.send_json({'type': 'stop'})
    messages = read_until(ws, is_final_status)

  types = [m['type'] for m in messages]
  assert 'intervention.cancelled' in types
  assert messages[-1]['payload']['status'] == 'stopped'
  assert messages[-1]['payload']['reason'] == 'moderator_stop'
  body = slow_client.get(f'/api/debates/{debate_id}').json()
  assert body['debate']['status'] == 'stopped'
  assert body['rounds'][-1]['status'] == 'cancelled'


def test_disconnect_keeps_the_debate_running_and_reconnect_replays(
  slow_client: TestClient,
) -> None:
  debate_id = create_debate(slow_client)

  with slow_client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start'})
    read_until(ws, lambda m: m['type'] == 'intervention.completed')

  with slow_client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    snapshot = ws.receive_json()
    payload = snapshot['payload']
    assert len(payload['interventions']) >= 1
    known = {i['id'] for i in payload['interventions']}
    if payload['debate']['status'] == 'stopped':
      messages: list[dict[str, Any]] = []
    else:
      messages = read_until(ws, is_final_status)
      assert messages[-1]['payload']['status'] == 'stopped'

  for message in messages:
    assert message['seq'] > snapshot['seq']
    if message['type'].startswith('intervention.'):
      assert message['intervention_id'] not in known
  live = payload['live_intervention']
  if live is not None:
    tail = ''.join(
      m['payload']['text']
      for m in messages
      if m['type'] == 'intervention.token'
      and m['intervention_id'] == live['intervention_id']
    )
    done = next(
      m['payload']['intervention']
      for m in messages
      if m['type'] == 'intervention.completed'
      and m['intervention_id'] == live['intervention_id']
    )
    assert live['text'] + tail == done['content']
  body = slow_client.get(f'/api/debates/{debate_id}').json()
  assert body['debate']['status'] == 'stopped'


def test_invalid_messages_get_an_error_and_keep_the_socket(
  client: TestClient,
) -> None:
  debate_id = create_debate(client)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_text('no es json')
    invalid = ws.receive_json()
    ws.send_json({'type': 'dance'})
    unknown = ws.receive_json()
    ws.send_json({'type': 'stop'})
    not_running = ws.receive_json()

  assert invalid['type'] == 'error'
  assert invalid['seq'] is None
  assert invalid['payload']['code'] == 'invalid_message'
  assert unknown['payload']['code'] == 'invalid_message'
  assert not_running['payload']['code'] == 'not_running'
  assert isinstance(not_running['payload']['message'], str)


def test_second_start_is_rejected(client: TestClient) -> None:
  debate_id = create_debate(client)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start'})
    read_until(ws, is_final_status)
    ws.send_json({'type': 'start'})
    error = ws.receive_json()

  assert error['type'] == 'error'
  assert error['payload']['code'] == 'not_startable'


def test_unknown_debate_closes_with_4404(client: TestClient) -> None:
  with client.websocket_connect('/ws/debates/nope') as ws:
    error = ws.receive_json()
    with pytest.raises(WebSocketDisconnect) as closed:
      ws.receive_json()

  assert error['type'] == 'error'
  assert error['payload']['code'] == 'debate_not_found'
  assert closed.value.code == 4404
