from typing import Any, Literal

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from agora.personas.seed import active_party_ids

PARTY_IDS = list(active_party_ids())

# A debate never finishes by itself: it ends with `stop` or its budget.
# Tests that run a debate "to completion" ask for a number of rounds
# (`create_debate(rounds=N)`, default 1); the WebSocket test session sends
# `stop` once the next round starts (so round N is closed and verified and
# round N + 1 is left `cancelled`; see `install_round_stop`), so the
# debate ends `stopped`.
DEFAULT_ROUNDS = 1
ROUND_TARGETS: dict[str, int] = {}
_AUTO_STOPPED: set[str] = set()
# A round has no turn limit, so two parties that keep mentioning each
# other would never end it: like a moderator, the test session sends
# `end_round` once a round holds this many interventions.
ROUND_TURN_VALVE = 12
_ROUND_TURNS: dict[str, int] = {}


def run_rounds(debate_id: str, rounds: int) -> None:
  ROUND_TARGETS[debate_id] = rounds


def install_round_stop(monkeypatch: pytest.MonkeyPatch) -> None:
  """Stop each debate once the round after its target starts, on the
  first message of any session that reads it."""
  ROUND_TARGETS.clear()
  _AUTO_STOPPED.clear()
  _ROUND_TURNS.clear()
  receive = WebSocketTestSession.receive_json

  def receive_json(
    self: WebSocketTestSession, mode: Literal['text', 'binary'] = 'text'
  ) -> Any:
    message = receive(self, mode)
    debate_id = message.get('debate_id')
    if debate_id is not None:
      if message.get('type') == 'round.started':
        _ROUND_TURNS[debate_id] = 0
      elif message.get('type') == 'intervention.completed':
        _ROUND_TURNS[debate_id] = _ROUND_TURNS.get(debate_id, 0) + 1
        if _ROUND_TURNS[debate_id] == ROUND_TURN_VALVE:
          self.send_json({'type': 'end_round'})
    if (
      message.get('type') == 'round.started'
      and debate_id is not None
      and debate_id not in _AUTO_STOPPED
      and message['payload']['round_number']
      > ROUND_TARGETS.get(debate_id, DEFAULT_ROUNDS)
    ):
      _AUTO_STOPPED.add(debate_id)
      self.send_json({'type': 'stop'})
    return message

  monkeypatch.setattr(WebSocketTestSession, 'receive_json', receive_json)


# Every debate is documentary: creating one needs an indexed document.
REFERENCE_DOCUMENT = (
  'referencia.txt',
  'Material de referencia sobre servicios públicos, sin partido.',
)


def ensure_indexed_document(client: TestClient) -> None:
  """Upload a neutral reference document unless one is indexed."""
  documents = client.get('/api/documents').json()
  if any(d['status'] == 'indexed' for d in documents):
    return
  name, text = REFERENCE_DOCUMENT
  response = client.post(
    '/api/documents', files={'file': (name, text.encode())}
  )
  assert response.status_code == 201, response.text
  assert response.json()['document']['status'] == 'indexed'


def create_debate(client: TestClient, **config: Any) -> str:
  party_ids = config.pop('party_ids', PARTY_IDS[:3])
  rounds = int(config.pop('rounds', DEFAULT_ROUNDS))
  ensure_indexed_document(client)
  response = client.post(
    '/api/debates',
    json={
      'question': '¿Cómo mejorar el transporte público?',
      'party_ids': party_ids,
      'config': {
        'max_words_per_intervention': 20,
        'pause_after_each_intervention': False,
        **config,
      },
    },
  )
  assert response.status_code == 201, response.text
  debate_id = str(response.json()['id'])
  run_rounds(debate_id, rounds)
  return debate_id


def read_until(
  ws: WebSocketTestSession,
  predicate: Any,
  *,
  limit: int = 5000,
) -> list[dict[str, Any]]:
  """Receive messages until `predicate(message)` holds (inclusive)."""
  messages: list[dict[str, Any]] = []
  for _ in range(limit):
    message = ws.receive_json()
    messages.append(message)
    if predicate(message):
      return messages
  raise AssertionError('expected message never arrived')


def read_until_all(
  ws: WebSocketTestSession,
  *predicates: Any,
  limit: int = 5000,
) -> list[dict[str, Any]]:
  """Receive messages until each predicate held once, in any order: an
  ack (sent by the command's task) and the events it confirms (sent by
  the subscription's task) have no fixed order on the socket."""
  pending = list(predicates)
  messages: list[dict[str, Any]] = []
  for _ in range(limit):
    message = ws.receive_json()
    messages.append(message)
    pending = [p for p in pending if not p(message)]
    if not pending:
      return messages
  raise AssertionError('expected messages never arrived')


def is_final_status(message: dict[str, Any]) -> bool:
  return message['type'] == 'debate.status' and message['payload'][
    'status'
  ] in (
    'finished',
    'stopped',
    'paused',
    'failed',
    'interrupted',
    'awaiting_verification',
  )
