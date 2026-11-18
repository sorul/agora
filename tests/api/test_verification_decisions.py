"""Moderator decisions on failed round verifications over WebSocket and
REST (FakeLLM and the hashing embedder; no network)."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api import app as app_module
from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import is_final_status, read_until
from tests.api.test_documentary_debates import upload_programs
from tests.api.test_round_verifications import create_documentary
from tests.orchestration.test_verification_decisions import FlakyVerifier

ATTEMPT_FIELDS = {
  'attempt',
  'status',
  'error',
  'cost_eur',
  'started_at',
  'completed_at',
}


@pytest.fixture
def verifier(monkeypatch: pytest.MonkeyPatch) -> FlakyVerifier:
  llm = FlakyVerifier()
  monkeypatch.setattr(app_module, 'build_inner_llm', lambda settings: llm)
  return llm


@pytest.fixture
def client(settings: Settings, verifier: FlakyVerifier) -> Iterator[TestClient]:
  with TestClient(create_app(settings)) as test_client:
    yield test_client


def send(client: TestClient, debate_id: str, type: str) -> list[dict[str, Any]]:
  """Send a control message and read until the next settled status."""
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': type})
    return read_until(ws, is_final_status)


def awaiting_debate(
  client: TestClient, *, upload: bool = True, **config: Any
) -> str:
  if upload:
    upload_programs(client)
  debate_id = create_documentary(client, **config)
  messages = send(client, debate_id, 'start')
  assert messages[-1]['payload']['status'] == 'awaiting_verification'
  assert messages[-1]['payload']['reason'] == 'verification_failed'
  return debate_id


def control_error(client: TestClient, debate_id: str, type: str) -> Any:
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': type})
    return ws.receive_json()


def test_failure_then_retry_continues_the_debate(
  client: TestClient, verifier: FlakyVerifier
) -> None:
  debate_id = awaiting_debate(client, rounds=2)
  detail = client.get(f'/api/debates/{debate_id}').json()
  assert detail['debate']['status'] == 'awaiting_verification'
  [failed] = detail['verifications']
  assert (failed['status'], failed['attempt']) == ('failed', 1)
  assert [set(a) for a in failed['attempts']] == [ATTEMPT_FIELDS]

  verifier.failing = False
  messages = send(client, debate_id, 'retry_verification')

  assert messages[-1]['payload']['status'] == 'finished'
  verified = [m['payload'] for m in messages if m['type'] == 'round.verified']
  assert [(v['round_number'], v['attempt']) for v in verified] == [
    (1, 2),
    (2, 1),
  ]
  detail = client.get(f'/api/debates/{debate_id}').json()
  assert detail['verifications'] == verified
  assert [a['status'] for a in verified[0]['attempts']] == [
    'failed',
    'completed',
  ]
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    snapshot = ws.receive_json()
  assert snapshot['payload']['verifications'] == verified


def test_skip_continues_without_verification(
  client: TestClient, verifier: FlakyVerifier
) -> None:
  debate_id = awaiting_debate(client)

  messages = send(client, debate_id, 'skip_verification')

  assert messages[-1]['payload']['status'] == 'finished'
  detail = client.get(f'/api/debates/{debate_id}').json()
  [skipped] = detail['verifications']
  assert skipped['status'] == 'skipped'
  assert skipped['error'].startswith('llm_error:')
  assert skipped['findings'] == []


def test_decisions_outside_awaiting_are_rejected(client: TestClient) -> None:
  upload_programs(client)
  debate_id = create_documentary(client)

  for type in ('retry_verification', 'skip_verification'):
    error = control_error(client, debate_id, type)
    assert error['type'] == 'error'
    assert error['seq'] is None
    assert error['payload']['code'] == 'not_awaiting_verification'
    assert 'verificación' in error['payload']['message']

  awaiting = awaiting_debate(client, upload=False)
  assert control_error(client, awaiting, 'start')['payload']['code'] == (
    'not_startable'
  )


def test_unknown_messages_list_the_decisions(client: TestClient) -> None:
  upload_programs(client)
  debate_id = create_documentary(client)

  error = control_error(client, debate_id, 'dance')

  assert error['payload']['code'] == 'invalid_message'
  assert 'retry_verification' in error['payload']['message']


def test_an_awaiting_debate_survives_a_restart(
  settings: Settings, verifier: FlakyVerifier
) -> None:
  with TestClient(create_app(settings)) as first:
    debate_id = awaiting_debate(first)

  verifier.failing = False
  with TestClient(create_app(settings)) as second:
    status = second.get(f'/api/debates/{debate_id}').json()['debate']
    messages = send(second, debate_id, 'retry_verification')

  assert status['status'] == 'awaiting_verification'
  assert messages[-1]['payload']['status'] == 'finished'
