"""A stopped debate is fully readable over REST without any LLM request
and without resuming it (brief §3 "Historical debate detail")."""

from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from agora.llm.fake import FakeLLM
from tests.api.helpers import PARTY_IDS, create_debate
from tests.api.test_documentary_debates import upload_programs

STATUS = 'debate.status'


def _status(message: dict[str, Any]) -> str | None:
  if message['type'] != STATUS:
    return None
  return str(message['payload']['status'])


def run_complete_debate(client: TestClient) -> str:
  """A documentary debate with a moderator message and a topic change,
  run until the moderator stops it (round 1 closed and fact-checked)."""
  upload_programs(client)
  debate_id = create_debate(
    client,
    party_ids=PARTY_IDS[:2],
    max_words_per_intervention=60,
    pause_after_each_intervention=True,
  )
  moderated = False
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start'})
    for _ in range(20_000):
      status = _status(ws.receive_json())
      if status == 'stopped':
        break
      if status != 'paused':
        continue
      if not moderated:
        moderated = True
        ws.send_json(
          {
            'type': 'moderator_message',
            'expected_status': 'paused',
            'payload': {
              'text': '¿Cuánto costaría?',
              'addressed_to': PARTY_IDS[1],
              'message_kind': 'question',
            },
          }
        )
        ws.send_json(
          {'type': 'change_topic', 'payload': {'topic': 'Movilidad rural'}}
        )
      ws.send_json({'type': 'resume', 'expected_status': 'paused'})
    else:
      raise AssertionError('the debate never stopped')
  return debate_id


class LLMSpy:
  """Counts every request reaching the fake provider."""

  def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
    self.calls = 0
    complete, stream = FakeLLM.complete, FakeLLM.stream

    async def spy_complete(llm: FakeLLM, request: Any) -> Any:
      self.calls += 1
      return await complete(llm, request)

    def spy_stream(llm: FakeLLM, request: Any) -> Any:
      self.calls += 1
      return stream(llm, request)

    monkeypatch.setattr(FakeLLM, 'complete', spy_complete)
    monkeypatch.setattr(FakeLLM, 'stream', spy_stream)


def test_a_stopped_debate_reads_completely_without_llm_requests(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  spy = LLMSpy(monkeypatch)
  debate_id = run_complete_debate(client)
  # The spy sees the debate's own requests, then none while reading.
  assert spy.calls > 0
  spy.calls = 0
  base = f'/api/debates/{debate_id}'

  detail = client.get(base).json()
  challenges = client.get(f'{base}/challenges')
  diagnostics = client.get(f'{base}/diagnostics')
  analytics = client.get(f'{base}/analytics')
  again = client.get(base).json()

  assert spy.calls == 0
  runner = cast(Any, client.app).state.runner
  assert not runner.is_running(debate_id)
  assert detail['debate']['status'] == again['debate']['status'] == 'stopped'
  assert again['interventions'] == detail['interventions']
  interventions = detail['interventions']
  kinds = {i['kind'] for i in interventions}
  # Transcript, moderator interventions and topic transitions.
  assert {'moderator', 'topic_change'} <= kinds
  assert len(kinds - {'moderator', 'topic_change'}) >= 1
  assert detail['current_topic'] == 'Movilidad rural'
  # Documentary citations with their persisted excerpt.
  cited = [c for i in interventions for c in i['citations']]
  assert cited and all(c['excerpt'] for c in cited)
  # Fact-checking results with their resolution (corrections and
  # unresolved contradictions derive from `status` / `resolution`).
  [verified] = [v for v in detail['verifications'] if v['round_number'] == 1]
  assert verified['status'] == 'completed'
  for finding in verified['findings']:
    assert {'status', 'resolution', 'evidence'} <= finding.keys()
  assert all('corrections' in i for i in interventions)
  # Challenges and responses, cost breakdown, operational diagnostics.
  assert challenges.status_code == 200
  assert isinstance(challenges.json(), list)
  assert detail['costs']['by_agent']
  assert diagnostics.status_code == 200
  assert diagnostics.json()['usage']
  assert analytics.status_code == 200
  assert analytics.json()['usage']['calls'] > 0
