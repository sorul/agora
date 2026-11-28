"""Pause / resume over the debate WebSocket (acks, dedupe, stale ids)."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import create_debate, is_final_status, read_until
from tests.api.test_moderator_commands import is_ack, stored_commands

# Long turns: the debate cannot finish before a pause is handled, even
# on a loaded machine.
SLOW = {'max_words_per_intervention': 200}


def is_token(message: dict[str, Any]) -> bool:
  return bool(message['type'] == 'intervention.token')


def statuses(messages: list[dict[str, Any]]) -> list[str]:
  return [
    m['payload']['status'] for m in messages if m['type'] == 'debate.status'
  ]


@pytest.fixture
def slow_settings(tmp_path: Path) -> Settings:
  return Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    fake_stream_delay_seconds=0.02,
    # Debates need an indexed document; never load a real model.
    embedding_backend='hashing',
  )


def test_pause_and_resume_are_acknowledged_after_persisting(
  slow_settings: Settings,
) -> None:
  with TestClient(create_app(slow_settings)) as client:
    debate_id = create_debate(client, **SLOW)
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json({'type': 'start', 'command_id': 'c-start'})
      # The start ack may follow the first token: wait for both.
      started = read_until(ws, is_ack)
      if not any(is_token(m) for m in started):
        read_until(ws, is_token)
      ws.send_json({'type': 'pause', 'command_id': 'c-pause'})
      paused = read_until(ws, is_ack)
      detail = client.get(f'/api/debates/{debate_id}').json()
      ws.send_json(
        {
          'type': 'resume',
          'command_id': 'c-resume',
          'expected_status': 'paused',
        }
      )
      resumed = read_until(ws, is_ack)
      if not any(is_final_status(m) for m in resumed):
        resumed += read_until(ws, is_final_status)

    assert paused[-1]['type'] == 'command.accepted'
    assert paused[-1]['payload'] == {'command_id': 'c-pause', 'type': 'pause'}
    # The ack follows the persisted `paused` status.
    assert statuses(paused)[-2:] == ['pausing', 'paused']
    assert any(m['type'] == 'intervention.cancelled' for m in paused)
    assert detail['debate']['status'] == 'paused'
    assert detail['debate']['status_reason'] == 'moderator_pause'
    ack = next(m for m in resumed if is_ack(m))
    assert ack['type'] == 'command.accepted'
    assert statuses(resumed)[0] == 'running'
    assert statuses(resumed)[-1] == 'stopped'
    assert stored_commands(slow_settings, debate_id) == [
      ('c-start', 'start', 'accepted', None),
      ('c-pause', 'pause', 'accepted', None),
      ('c-resume', 'resume', 'accepted', None),
    ]


def test_duplicate_and_stale_pause_resume_commands(
  slow_settings: Settings,
) -> None:
  with TestClient(create_app(slow_settings)) as client:
    debate_id = create_debate(client, **SLOW)
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json({'type': 'resume', 'command_id': 'r-0'})
      not_resumable = read_until(ws, is_ack)[-1]
      ws.send_json({'type': 'start'})
      read_until(ws, is_token)
      ws.send_json(
        {'type': 'resume', 'command_id': 'r-1', 'expected_status': 'paused'}
      )
      stale = read_until(ws, is_ack)[-1]
      ws.send_json({'type': 'pause', 'command_id': 'p-1'})
      read_until(ws, is_ack)
      # Same id again: the stored ack is replayed, nothing is applied.
      ws.send_json({'type': 'pause', 'command_id': 'p-1'})
      replay = ws.receive_json()
      ws.send_json({'type': 'pause', 'command_id': 'p-2'})
      idempotent = ws.receive_json()
      ws.send_json({'type': 'resume', 'command_id': 'r-2'})
      read_until(ws, is_ack)
      ws.send_json({'type': 'resume', 'command_id': 'r-3'})
      running = read_until(ws, is_ack)[-1]
      ws.send_json({'type': 'resume', 'command_id': 'r-2'})
      replayed_resume = read_until(ws, is_ack)[-1]
      ws.send_json({'type': 'stop', 'command_id': 's-1'})
      stopped = read_until(ws, is_ack)[-1]

  assert not_resumable['payload']['code'] == 'not_resumable'
  assert stale['payload']['code'] == 'stale_command'
  assert replay['type'] == 'command.accepted'
  assert replay['payload'] == {'command_id': 'p-1', 'type': 'pause'}
  assert idempotent['type'] == 'command.accepted'
  assert running['payload']['code'] == 'already_running'
  assert stopped['type'] == 'command.accepted'
  assert replayed_resume['type'] == 'command.accepted'
  types = [row[1:] for row in stored_commands(slow_settings, debate_id)]
  assert types.count(('resume', 'accepted', None)) == 1


def test_a_paused_debate_is_not_resumed_by_a_restart_or_reconnect(
  slow_settings: Settings,
) -> None:
  with TestClient(create_app(slow_settings)) as first:
    debate_id = create_debate(first, **SLOW)
    with first.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json({'type': 'start'})
      read_until(ws, is_token)
      ws.send_json({'type': 'pause', 'command_id': 'p-1'})
      read_until(ws, is_ack)

  with TestClient(create_app(slow_settings)) as second:
    with second.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      snapshot = ws.receive_json()
    assert snapshot['payload']['debate']['status'] == 'paused'
    runner = second.app.state.runner  # type: ignore[attr-defined]
    assert not runner.is_running(debate_id)
    with second.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json({'type': 'resume', 'command_id': 'r-1'})
      messages = read_until(ws, is_ack)
      if not any(is_final_status(m) for m in messages):
        messages += read_until(ws, is_final_status)

  ack = next(m for m in messages if is_ack(m))
  assert ack['type'] == 'command.accepted'
  assert statuses(messages)[-1] == 'stopped'
