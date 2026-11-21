from typing import Any

from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from agora.personas.seed import active_party_ids

PARTY_IDS = list(active_party_ids())


def create_debate(client: TestClient, **config: Any) -> str:
  party_ids = config.pop('party_ids', PARTY_IDS[:3])
  response = client.post(
    '/api/debates',
    json={
      'question': '¿Cómo mejorar el transporte público?',
      'party_ids': party_ids,
      'config': {
        'rounds': 1,
        'max_words_per_intervention': 20,
        'grounding_mode': 'simulation',
        'pause_after_each_intervention': False,
        **config,
      },
    },
  )
  assert response.status_code == 201, response.text
  return str(response.json()['id'])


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
