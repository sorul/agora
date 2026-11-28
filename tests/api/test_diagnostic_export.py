"""`GET /api/debates/{id}/diagnostics/export`: a debate's operational
diagnostics as one JSON document for investigating failures (brief §10),
without credentials, prompts, document contents or model reasoning."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import create_debate
from tests.api.test_debate_history import sql
from tests.api.test_documentary_debates import PROGRAMS
from tests.api.test_historical_detail import LLMSpy, run_complete_debate

FAKE_KEY = 'sk-test-SECRET-0123456789'
PROMPT_SENTINEL = 'PROMPT-SENTINEL eres el portavoz'
REASONING_SENTINEL = 'REASONING-SENTINEL primero pienso'


def diagnostics(client: TestClient, debate_id: str) -> Any:
  return client.get(f'/api/debates/{debate_id}/diagnostics/export')


@pytest.fixture
def stopped(client: TestClient) -> str:
  return run_complete_debate(client)


def test_export_is_a_versioned_json_download(
  client: TestClient, stopped: str
) -> None:
  response = diagnostics(client, stopped)

  assert response.status_code == 200
  assert response.headers['content-type'].startswith('application/json')
  disposition = response.headers['content-disposition']
  assert disposition.startswith('attachment; filename="')
  assert disposition.endswith('-diagnostics.json"')
  body = response.json()
  assert body['schema_version'] == 2
  assert body['kind'] == 'agora.debate_diagnostics'
  assert body['generated_at']
  assert body['debate']['id'] == stopped
  assert body['debate']['status'] == 'stopped'
  assert set(body['excluded']) >= {
    'credentials',
    'prompts',
    'document_contents',
    'transcript_text',
    'model_reasoning',
  }


def test_export_holds_the_operational_record(
  client: TestClient, stopped: str
) -> None:
  body = diagnostics(client, stopped).json()
  analytics = client.get(f'/api/debates/{stopped}/analytics').json()

  # Correlation identifiers, timestamps and components on every event.
  events = body['events']
  assert events
  for event in events:
    assert event['debate_id'] == stopped
    assert event['ts']
    assert event['component']
    assert 'round_number' in event and 'intervention_id' in event
  kinds = {e['kind'] for e in events}
  assert {'speaker_selected', 'moderator_command', 'topic_changed'} <= kinds
  commands = [e for e in events if e['kind'] == 'moderator_command']
  # (The final `stop` may settle after the stopped status is read.)
  assert {e['payload']['type'] for e in commands} >= {
    'start',
    'moderator_message',
    'change_topic',
    'resume',
  }
  assert body['rounds'] and body['rounds'][0]['started_at']
  # Models, providers, tokens and costs (the analytics, not recomputed).
  assert body['models']['used']
  for used in body['models']['used']:
    assert used['model'] and 'provider' in used and used['calls'] > 0
  calls = body['llm_calls']
  assert calls and all(c['call_id'] and c['model'] for c in calls)
  assert {'prompt_tokens', 'completion_tokens', 'cost_eur'} <= set(calls[0])
  assert body['analytics']['usage']['calls'] == analytics['usage']['calls']
  assert body['analytics']['usage']['calls'] == len(calls)
  # Retrieval statistics and coordination decisions.
  assert body['retrieval']['logs']
  assert 'query_sha256' in body['retrieval']['logs'][0]
  assert 'cache_hit_rate' in body['analytics']['retrieval']
  decisions = body['coordination']['decisions']
  assert decisions and all(d['kind'] == 'speaker_selected' for d in decisions)
  assert 'rule' in decisions[0]['payload']
  assert body['errors']['debate_failure'] is None
  assert isinstance(body['errors']['execution_failures'], list)
  assert isinstance(body['errors']['failed_llm_calls'], list)
  assert (
    body['moderator_commands'] == []
    or 'status' in (body['moderator_commands'][0])
  )


def test_export_lists_errors_of_a_failed_debate(
  client: TestClient, stopped: str
) -> None:
  sql(
    client,
    "UPDATE debates SET status = 'failed', status_reason = 'llm_timeout'"
    ' WHERE id = ?',
    (stopped,),
  )
  sql(
    client,
    # A row stored before migration 30: no end reason (`unknown`).
    "UPDATE cost_records SET accounting_status = 'incomplete',"
    ' end_reason = NULL'
    ' WHERE rowid = (SELECT MIN(rowid) FROM cost_records WHERE'
    ' debate_id = ?)',
    (stopped,),
  )
  sql(
    client,
    'INSERT INTO debate_trace_events (debate_id, ts, kind, payload,'
    " created_at) VALUES (?, '2026-11-25T10:00:00+00:00',"
    " 'execution_failed', ?, '2026-11-25T10:00:00+00:00')",
    (stopped, json.dumps({'reason': 'llm_timeout', 'error_type': 'X'})),
  )

  errors = diagnostics(client, stopped).json()['errors']

  assert errors['debate_failure'] == {
    'status': 'failed',
    'reason': 'llm_timeout',
  }
  (failure,) = errors['execution_failures']
  assert failure['payload']['reason'] == 'llm_timeout'
  (call,) = errors['failed_llm_calls']
  assert call['accounting_status'] == 'incomplete'
  assert (call['end_reason'], call['outcome']) == (None, 'unknown')
  assert call['call_id']


def test_export_excludes_prompts_reasoning_documents_and_text(
  client: TestClient, stopped: str
) -> None:
  sql(
    client,
    'INSERT INTO debate_trace_events (debate_id, ts, kind, payload,'
    " created_at) VALUES (?, '2026-11-25T10:00:00+00:00', 'retrieval',"
    " ?, '2026-11-25T10:00:00+00:00')",
    (
      stopped,
      json.dumps(
        {
          'cache_hit': False,
          'prompt': PROMPT_SENTINEL,
          'messages': [{'role': 'system', 'content': PROMPT_SENTINEL}],
          'nested': {'reasoning': REASONING_SENTINEL},
          'thinking': REASONING_SENTINEL,
          'reasoning_content': REASONING_SENTINEL,
        }
      ),
    ),
  )
  detail = client.get(f'/api/debates/{stopped}').json()

  text = diagnostics(client, stopped).text

  assert PROMPT_SENTINEL not in text
  assert REASONING_SENTINEL not in text
  for _, content in PROGRAMS.values():
    assert content[:40] not in text
  for intervention in detail['interventions']:
    assert intervention['content'].strip()[:40] not in text
  assert '¿Cuánto costaría?' not in text
  assert 'Movilidad rural' not in text


def test_export_never_contains_credentials(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
  monkeypatch.setenv('OPENAI_API_KEY', FAKE_KEY)
  monkeypatch.setenv('AGORA_OPENAI_API_KEY', FAKE_KEY)
  data_dir = tmp_path / 'private-data-dir'
  settings = Settings(
    _env_file=None,
    data_dir=data_dir,
    fake_stream_delay_seconds=0.0,
    embedding_backend='hashing',
    retrieval_min_score=0.05,
    openai_api_key=FAKE_KEY,  # type: ignore[call-arg]
  )
  with TestClient(create_app(settings)) as client:
    debate_id = run_complete_debate(client)
    sql(
      client,
      'INSERT INTO debate_trace_events (debate_id, ts, kind, payload,'
      " created_at) VALUES (?, '2026-11-25T10:00:00+00:00',"
      " 'execution_failed', ?, '2026-11-25T10:00:00+00:00')",
      (debate_id, json.dumps({'api_key': FAKE_KEY, 'detail': FAKE_KEY})),
    )
    text = diagnostics(client, debate_id).text

  assert FAKE_KEY not in text
  assert 'private-data-dir' not in text


def test_export_works_for_any_status_without_llm_requests(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  created = create_debate(client)
  spy = LLMSpy(monkeypatch)

  response = diagnostics(client, created)

  assert response.status_code == 200
  body = response.json()
  assert body['debate']['status'] == 'created'
  assert body['events'] == [] and body['llm_calls'] == []
  assert spy.calls == 0
  detail = client.get(f'/api/debates/{created}').json()
  assert detail['debate']['status'] == 'created'


def test_export_of_an_unknown_debate_is_404(client: TestClient) -> None:
  response = diagnostics(client, 'nope')

  assert response.status_code == 404
  assert response.json()['detail'] == 'Debate no encontrado.'


def test_export_lists_search_requests_apart_from_llm_calls(
  client: TestClient, stopped: str
) -> None:
  sql(
    client,
    'INSERT INTO cost_records (debate_id, agent_id, round_number,'
    ' purpose, model, prompt_tokens, completion_tokens, cost_eur,'
    ' estimated, pricing_source, created_at, call_id, accounting_status)'
    " VALUES (?, 'fact_checker', 1, 'search', 'search:fake', 0, 0,"
    " '0.005', 0, 'search_price', '2026-11-25T10:00:00+00:00',"
    " 'search-1', 'incomplete')",
    (stopped,),
  )
  analytics = client.get(f'/api/debates/{stopped}/analytics').json()

  body = diagnostics(client, stopped).json()

  (search,) = body['search_requests']
  assert search['call_id'] == 'search-1'
  assert search['provider'] == 'search:fake'
  assert search['cost_eur'] == '0.005'
  assert 'search-1' not in {c['call_id'] for c in body['llm_calls']}
  assert [r['call_id'] for r in body['errors']['failed_search_requests']] == [
    'search-1'
  ]
  assert body['analytics']['search']['requests'] == 1
  assert analytics['search']['requests'] == 1
  assert body['analytics']['usage']['calls'] == len(body['llm_calls'])


def test_expected_cancellations_are_not_errors(
  client: TestClient, stopped: str
) -> None:
  # Brief §12: a gap web-search retry and a moderator stop cancel calls
  # on purpose; a provider error is a failure.
  for reason, status in (
    ('cancelled_web_search_retry', 'incomplete'),
    ('cancelled_moderator_stop', 'incomplete'),
    ('failed_provider', 'incomplete'),
  ):
    sql(
      client,
      'UPDATE cost_records SET accounting_status = ?, end_reason = ?'
      ' WHERE rowid = (SELECT MIN(rowid) FROM cost_records WHERE'
      " debate_id = ? AND (end_reason IS NULL OR end_reason = 'completed'))",
      (status, reason, stopped),
    )

  body = diagnostics(client, stopped).json()

  failed = body['errors']['failed_llm_calls']
  assert [c['end_reason'] for c in failed] == ['failed_provider']
  assert failed[0]['outcome'] == 'failed'
  outcomes = body['call_outcomes']['llm_calls']
  assert sorted(c['end_reason'] for c in outcomes['cancelled']) == [
    'cancelled_moderator_stop',
    'cancelled_web_search_retry',
  ]
  counts = outcomes['by_end_reason']
  assert counts['cancelled_web_search_retry'] == 1
  assert counts['failed_provider'] == 1
  assert sum(counts.values()) == len(body['llm_calls'])
  usage = body['analytics']['usage']
  assert (usage['failed_calls'], usage['cancelled_calls']) == (1, 2)
