"""Moderator messages and topic changes over the debate WebSocket: acks,
live announcement, snapshot on reconnect and the REST detail."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import (
  PARTY_IDS,
  create_debate,
  is_final_status,
  read_until,
  read_until_all,
)
from tests.api.test_moderator_commands import is_ack, stored_commands

SLOW = {'max_words_per_intervention': 200}


def is_token(message: dict[str, Any]) -> bool:
  return bool(message['type'] == 'intervention.token')


def ack_for(command_id: str) -> Any:
  """The predicate of the ack of `command_id` (acks and events have no
  fixed order on the socket, see `read_until_all`)."""

  def matches(message: dict[str, Any]) -> bool:
    return bool(
      is_ack(message) and message['payload']['command_id'] == command_id
    )

  return matches


def is_moderator_row(message: dict[str, Any]) -> bool:
  return bool(
    message['type'] == 'intervention.completed'
    and message['payload']['intervention']['speaker_id'] == 'moderator'
  )


def is_round_completed(message: dict[str, Any]) -> bool:
  return bool(message['type'] == 'round.completed')


def is_paused(message: dict[str, Any]) -> bool:
  return bool(
    message['type'] == 'debate.status'
    and message['payload']['status'] == 'paused'
  )


@pytest.fixture
def slow_settings(tmp_path: Path) -> Settings:
  return Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    fake_stream_delay_seconds=0.02,
    # Debates need an indexed document; never load a real model.
    embedding_backend='hashing',
  )


def test_moderator_rows_are_acked_announced_and_in_the_snapshot(
  slow_settings: Settings,
) -> None:
  with TestClient(create_app(slow_settings)) as client:
    debate_id = create_debate(client, **SLOW)
    target = PARTY_IDS[1]
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json({'type': 'start', 'command_id': 'c-start'})
      read_until_all(ws, is_token, ack_for('c-start'))
      ws.send_json({'type': 'pause', 'command_id': 'c-pause'})
      read_until(ws, ack_for('c-pause'))
      ws.send_json(
        {
          'type': 'moderator_message',
          'command_id': 'c-msg',
          'expected_status': 'paused',
          'payload': {
            'text': ' ¿Cuánto costaría? ',
            'addressed_to': target,
            'message_kind': 'challenge',
          },
        }
      )
      message = read_until_all(ws, ack_for('c-msg'), is_moderator_row)
      ws.send_json(
        {
          'type': 'change_topic',
          'command_id': 'c-topic',
          'payload': {'topic': 'Movilidad rural'},
        }
      )
      topic = read_until(ws, ack_for('c-topic'))
      ws.send_json(
        {
          'type': 'moderator_message',
          'command_id': 'c-bad',
          'payload': {'text': 'Hola', 'addressed_to': 'nadie'},
        }
      )
      rejected = read_until(ws, ack_for('c-bad'))[-1]

    # A reconnecting client gets both rows in the snapshot, in order.
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      snapshot = ws.receive_json()
    detail = client.get(f'/api/debates/{debate_id}').json()

  assert [m for m in message if ack_for('c-msg')(m)] == [
    {
      'type': 'command.accepted',
      'debate_id': debate_id,
      'intervention_id': None,
      'seq': None,
      'payload': {'command_id': 'c-msg', 'type': 'moderator_message'},
    }
  ]
  [announced] = [m for m in message if is_moderator_row(m)]
  row = announced['payload']['intervention']
  assert row['speaker_id'] == 'moderator'
  assert row['kind'] == 'moderator'
  assert row['content'] == '¿Cuánto costaría?'
  assert row['addressed_to'] == [target]
  assert row['message_kind'] == 'challenge'
  assert topic[-1]['type'] == 'command.accepted'
  assert rejected['type'] == 'command.rejected'
  assert rejected['payload']['code'] == 'invalid_recipient'
  assert rejected['payload']['message'] == (
    'El destinatario no es un partido participante en este debate.'
  )
  # Persisted only: the debate stays paused.
  assert detail['debate']['status'] == 'paused'
  assert detail['current_topic'] == 'Movilidad rural'
  kinds = [i['kind'] for i in detail['interventions']]
  assert kinds[-2:] == ['moderator', 'topic_change']
  sequences = [i['sequence'] for i in detail['interventions']]
  assert sequences == sorted(sequences)
  assert snapshot['type'] == 'debate.snapshot'
  assert snapshot['payload']['interventions'] == detail['interventions']
  assert (
    snapshot['payload']['interventions'][-2]['event_seq'] == (announced['seq'])
  )
  assert stored_commands(slow_settings, debate_id) == [
    ('c-start', 'start', 'accepted', None),
    ('c-pause', 'pause', 'accepted', None),
    ('c-msg', 'moderator_message', 'accepted', None),
    ('c-topic', 'change_topic', 'accepted', None),
    ('c-bad', 'moderator_message', 'rejected', 'invalid_recipient'),
  ]


def test_without_topic_changes_the_current_topic_is_the_question(
  slow_settings: Settings,
) -> None:
  with TestClient(create_app(slow_settings)) as client:
    debate_id = create_debate(client)
    detail = client.get(f'/api/debates/{debate_id}').json()

  assert detail['current_topic'] == detail['debate']['question']
  assert detail['interventions'] == []


def test_message_while_streaming_keeps_the_debate_running(
  slow_settings: Settings,
) -> None:
  with TestClient(create_app(slow_settings)) as client:
    debate_id = create_debate(client, parallel_openings=False, **SLOW)
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json({'type': 'start', 'command_id': 'c-start'})
      read_until_all(ws, is_token, ack_for('c-start'))
      ws.send_json(
        {
          'type': 'moderator_message',
          'command_id': 'c-msg',
          'payload': {'text': '¿Y el coste?', 'addressed_to': PARTY_IDS[2]},
        }
      )
      acked = read_until(ws, ack_for('c-msg'))
      rest = read_until(ws, is_final_status)

  messages = acked + rest
  assert acked[-1]['type'] == 'command.accepted'
  cancelled = [m for m in messages if m['type'] == 'intervention.cancelled']
  assert [m['payload'] for m in cancelled] == [{'reason': 'moderator_message'}]
  statuses = [
    m['payload']['status'] for m in messages if m['type'] == 'debate.status'
  ]
  assert 'paused' not in statuses
  assert 'pausing' not in statuses
  assert statuses[-1] == 'stopped'
  started = [m for m in messages if m['type'] == 'intervention.started']
  assert started[0]['payload']['party_id'] == PARTY_IDS[2]
  assert started[0]['payload']['reason'] == 'moderator_priority'


def test_end_round_while_paused_completes_the_round_and_stays_paused(
  slow_settings: Settings,
) -> None:
  with TestClient(create_app(slow_settings)) as client:
    debate_id = create_debate(client, **SLOW)
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json({'type': 'start', 'command_id': 'c-start'})
      read_until_all(ws, is_token, ack_for('c-start'))
      ws.send_json({'type': 'pause', 'command_id': 'c-pause'})
      read_until(ws, ack_for('c-pause'))
      ws.send_json(
        {
          'type': 'end_round',
          'command_id': 'c-end',
          'expected_status': 'paused',
        }
      )
      messages = read_until_all(ws, ack_for('c-end'), is_round_completed)
      ws.send_json({'type': 'stop', 'command_id': 'c-stop'})
      read_until(ws, is_final_status)
    rounds = client.get(f'/api/debates/{debate_id}').json()['rounds']

  [ack] = [m for m in messages if ack_for('c-end')(m)]
  assert ack['type'] == 'command.accepted'
  assert ack['payload'] == {
    'command_id': 'c-end',
    'type': 'end_round',
  }
  completed = [m for m in messages if m['type'] == 'round.completed']
  assert [m['payload']['reason'] for m in completed] == ['moderator_ended']
  assert rounds[0]['status'] == 'completed'
