"""Moderator command protocol over the WebSocket (ids, acks, dedupe)."""

import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import create_debate, is_final_status, read_until


def is_ack(message: dict[str, Any]) -> bool:
  return message['type'] in ('command.accepted', 'command.rejected')


def read_ack(ws: WebSocketTestSession) -> dict[str, Any]:
  return read_until(ws, is_ack)[-1]


def stored_commands(settings: Settings, debate_id: str) -> list[Any]:
  with sqlite3.connect(settings.database_path) as conn:
    return conn.execute(
      'SELECT command_id, type, status, code FROM moderator_commands'
      ' WHERE debate_id = ? ORDER BY created_at',
      (debate_id,),
    ).fetchall()


def force_status(settings: Settings, debate_id: str, status: str) -> None:
  with sqlite3.connect(settings.database_path) as conn:
    conn.execute(
      "UPDATE debates SET status = ?, status_reason = 'server_crash'"
      ' WHERE id = ?',
      (status, debate_id),
    )


def test_start_with_an_id_is_acknowledged_after_running(
  client: TestClient, settings: Settings
) -> None:
  debate_id = create_debate(client)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start', 'command_id': 'c-1'})
    messages = read_until(ws, is_ack)
    if not any(is_final_status(m) for m in messages):
      messages += read_until(ws, is_final_status)

  ack = next(m for m in messages if is_ack(m))
  assert ack == {
    'type': 'command.accepted',
    'debate_id': debate_id,
    'intervention_id': None,
    'seq': None,
    'payload': {'command_id': 'c-1', 'type': 'start'},
  }
  statuses = [
    m['payload']['status'] for m in messages if m['type'] == 'debate.status'
  ]
  assert statuses[0] == 'running'
  assert statuses[-1] == 'stopped'
  assert stored_commands(settings, debate_id) == [
    ('c-1', 'start', 'accepted', None)
  ]


def test_a_duplicate_id_replays_the_ack_without_reapplying(
  client: TestClient, settings: Settings
) -> None:
  debate_id = create_debate(client)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start', 'command_id': 'c-1'})
    read_until(ws, is_ack)
    read_until(ws, is_final_status)
    ws.send_json({'type': 'start', 'command_id': 'c-1'})
    replay = ws.receive_json()
    ws.send_json({'type': 'start', 'command_id': 'c-2'})
    rejected = ws.receive_json()

  assert replay['type'] == 'command.accepted'
  assert replay['payload'] == {'command_id': 'c-1', 'type': 'start'}
  assert rejected['type'] == 'command.rejected'
  assert rejected['seq'] is None
  assert rejected['payload']['command_id'] == 'c-2'
  assert rejected['payload']['type'] == 'start'
  assert rejected['payload']['code'] == 'not_startable'
  assert isinstance(rejected['payload']['message'], str)
  assert stored_commands(settings, debate_id) == [
    ('c-1', 'start', 'accepted', None),
    ('c-2', 'start', 'rejected', 'not_startable'),
  ]


@pytest.fixture
def slow_settings(tmp_path: Path) -> Settings:
  return Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    fake_stream_delay_seconds=0.01,
    # Debates need an indexed document; never load a real model.
    embedding_backend='hashing',
  )


def test_a_replayed_rejection_never_applies_later(
  slow_settings: Settings,
) -> None:
  with TestClient(create_app(slow_settings)) as client:
    debate_id = create_debate(client, max_words_per_intervention=60)
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json({'type': 'stop', 'command_id': 'stop-1'})
      first = read_ack(ws)
      ws.send_json({'type': 'start'})
      read_until(ws, lambda m: m['type'] == 'intervention.token')
      # Same id while running: the stored rejection is replayed and the
      # debate keeps running.
      ws.send_json({'type': 'stop', 'command_id': 'stop-1'})
      replay = read_ack(ws)
      messages = read_until(ws, is_final_status)

  assert first['payload']['code'] == 'not_running'
  assert replay == first
  assert messages[-1]['payload']['status'] == 'stopped'


def test_a_stale_command_is_rejected(
  client: TestClient, settings: Settings
) -> None:
  debate_id = create_debate(client)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(
      {'type': 'start', 'command_id': 'c-1', 'expected_status': 'paused'}
    )
    stale = ws.receive_json()

  assert stale['type'] == 'command.rejected'
  assert stale['payload']['code'] == 'stale_command'
  detail = client.get(f'/api/debates/{debate_id}').json()
  assert detail['debate']['status'] == 'created'
  assert stored_commands(settings, debate_id) == [
    ('c-1', 'start', 'rejected', 'stale_command')
  ]


def test_a_matching_expected_status_is_accepted(client: TestClient) -> None:
  debate_id = create_debate(client)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(
      {'type': 'start', 'command_id': 'c-1', 'expected_status': 'created'}
    )
    ack = read_ack(ws)
    read_until(ws, is_final_status)

  assert ack['type'] == 'command.accepted'


@pytest.mark.parametrize(
  'message',
  [
    {'type': 'start', 'command_id': ''},
    {'type': 'start', 'command_id': 'x' * 65},
    {'type': 'start', 'command_id': 'con espacio'},
    {'type': 'start', 'command_id': 7},
  ],
)
def test_invalid_command_ids_are_invalid_messages(
  client: TestClient, message: dict[str, Any]
) -> None:
  debate_id = create_debate(client)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(message)
    error = ws.receive_json()

  assert error['type'] == 'error'
  assert error['payload']['code'] == 'invalid_message'


@pytest.mark.parametrize(
  'message',
  [
    {'type': 'dance', 'command_id': 'c-1'},
    {'type': 'start', 'command_id': 'c-1', 'payload': []},
    {'type': 'start', 'command_id': 'c-1', 'expected_status': 'bailando'},
  ],
)
def test_malformed_commands_with_an_id_are_rejected(
  client: TestClient, settings: Settings, message: dict[str, Any]
) -> None:
  debate_id = create_debate(client)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(message)
    rejected = ws.receive_json()

  assert rejected['type'] == 'command.rejected'
  assert rejected['payload']['command_id'] == 'c-1'
  assert rejected['payload']['type'] == message['type']
  assert rejected['payload']['code'] == 'invalid_message'
  # Nothing to replay: a malformed message changes nothing.
  assert stored_commands(settings, debate_id) == []


@pytest.mark.parametrize('command_id', [None, 'stop-1'])
def test_stop_of_an_interrupted_debate_persists_stopped(
  client: TestClient, settings: Settings, command_id: str | None
) -> None:
  debate_id = create_debate(client)
  force_status(settings, debate_id, 'interrupted')
  message: dict[str, Any] = {'type': 'stop'}
  if command_id is not None:
    message['command_id'] = command_id

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(message)
    messages = read_until(
      ws,
      lambda m: is_ack(m) if command_id else is_final_status(m),
    )

  statuses = [m for m in messages if m['type'] == 'debate.status']
  if command_id is not None:
    assert messages[-1]['type'] == 'command.accepted'
  else:
    assert statuses[-1]['payload']['status'] == 'stopped'
  assert not any(m['type'] == 'error' for m in messages)
  detail = client.get(f'/api/debates/{debate_id}').json()
  assert detail['debate']['status'] == 'stopped'
  assert detail['debate']['status_reason'] == 'moderator_stop'


def traced_commands(settings: Settings, debate_id: str) -> list[Any]:
  with sqlite3.connect(settings.database_path) as conn:
    return conn.execute(
      "SELECT json_extract(payload, '$.command_id'),"
      " json_extract(payload, '$.outcome'), json_extract(payload, '$.code')"
      ' FROM debate_trace_events WHERE debate_id = ?'
      " AND kind = 'moderator_command' ORDER BY id",
      (debate_id,),
    ).fetchall()


def test_a_resent_command_id_is_traced_once(
  client: TestClient, settings: Settings
) -> None:
  debate_id = create_debate(client)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    for _ in range(2):
      ws.send_json({'type': 'resume', 'command_id': 'r-1'})
      read_ack(ws)

    # Written in the background after the ack: wait for it, then for a
    # duplicate that would follow it.
    deadline = time.monotonic() + 5
    while not traced_commands(settings, debate_id):
      assert time.monotonic() < deadline, 'the command was never traced'
      time.sleep(0.02)
    time.sleep(0.2)

  assert traced_commands(settings, debate_id) == [
    ('r-1', 'rejected', 'not_resumable')
  ]
