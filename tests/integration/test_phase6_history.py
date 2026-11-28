"""Phase 6 end to end (brief §14, scenarios 1-5, 8 and 9): the real app,
REST and the debate WebSocket with the scripted `FakeLLM`, the hashing
embedder, Qdrant local mode and SQLite under `tmp_path` (no network, no
paid calls).

- A documentary debate runs with an automatic pause after each
  intervention, resumed between turns, until the moderator stops it
  (D2: `stopped` is completed; D6: automatic pauses).
- Its history entry, read-only detail, Markdown / JSON transcript and
  diagnostics export, duplicated configuration and analytics are read
  back without any LLM request.
- A moderator pause, resume and round verification.
- A second app on the same data directory (a backend restart) keeps
  everything, and a debate left `running` by a crash becomes
  `interrupted`.
"""

import asyncio
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from agora.api import app as app_module
from agora.api.app import create_app
from agora.config import Settings
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.litellm_client import LiteLLMClient
from tests.api.helpers import PARTY_IDS, ensure_indexed_document, run_rounds
from tests.api.test_crash_recovery import leave_a_crashed_debate
from tests.integration.test_phase4_moderation import (
  command,
  detail,
  exchange,
  findings,
  is_status,
  party_turns,
  read_until,
)

QUESTION = '¿Cómo mejorar el transporte público?'
PARTIES = PARTY_IDS[:2]
TITLE = 'Transporte público 2026'


@pytest.fixture(autouse=True)
def _fake_backend_only(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
  """Any call into the real provider adapter fails the test."""

  def refuse(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError('the litellm adapter must never be used')

  for name in ('__init__', 'complete', 'stream'):
    monkeypatch.setattr(LiteLLMClient, name, refuse)
  yield


@pytest.fixture
def llm(monkeypatch: pytest.MonkeyPatch) -> FakeLLM:
  fake = FakeLLM(responder=SpanishDebateResponder())
  monkeypatch.setattr(app_module, 'build_inner_llm', lambda settings: fake)
  return fake


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
  return phase6_settings(tmp_path)


@pytest.fixture
def client(settings: Settings, llm: FakeLLM) -> Iterator[TestClient]:
  with TestClient(create_app(settings)) as test_client:
    yield test_client


def phase6_settings(tmp_path: Path, **overrides: Any) -> Settings:
  values: dict[str, Any] = {
    'data_dir': tmp_path / 'data',
    'fake_stream_delay_seconds': 0.0,
    'embedding_backend': 'hashing',
    'retrieval_min_score': 0.05,
    'fake_price_usd_per_1k_tokens': Decimal('0.005'),
    **overrides,
  }
  return Settings(_env_file=None, **values)


def new_debate(client: TestClient, **config: Any) -> str:
  ensure_indexed_document(client)
  response = client.post(
    '/api/debates',
    json={
      'question': QUESTION,
      'party_ids': PARTIES,
      'config': {
        'max_words_per_intervention': 40,
        'pause_after_each_intervention': True,
        **config,
      },
    },
  )
  assert response.status_code == 201, response.text
  debate_id = str(response.json()['id'])
  run_rounds(debate_id, 1)
  return debate_id


def status_of(message: dict[str, Any]) -> str | None:
  if message['type'] != 'debate.status':
    return None
  return str(message['payload']['status'])


def run_with_auto_pauses(
  ws: WebSocketTestSession, debate_id: str
) -> tuple[int, list[dict[str, Any]]]:
  """Start the debate and resume after every automatic pause until the
  moderator's stop (sent by the test session once round 2 opens); the
  number of pauses and every message read."""
  ws.send_json(command('start', 'c-start'))
  pauses = 0
  messages: list[dict[str, Any]] = []
  for _ in range(20_000):
    message = ws.receive_json()
    messages.append(message)
    status = status_of(message)
    if status == 'stopped':
      return pauses, messages
    assert status not in ('failed', 'interrupted'), message
    if status == 'paused':
      pauses += 1
      ws.send_json(command('resume', f'r-{pauses}', expected_status='paused'))
  raise AssertionError(f'{debate_id} never stopped')


def completed_debate(client: TestClient, **config: Any) -> str:
  """Scenario 1: a documentary debate completed by the moderator."""
  debate_id = new_debate(client, **config)
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    run_with_auto_pauses(ws, debate_id)
  return debate_id


def rows(settings: Settings, statement: str, *params: Any) -> list[Any]:
  with sqlite3.connect(settings.database_path) as conn:
    return conn.execute(statement, params).fetchall()


def export(client: TestClient, debate_id: str, fmt: str) -> Any:
  response = client.get(
    f'/api/debates/{debate_id}/export', params={'format': fmt}
  )
  assert response.status_code == 200, response.text
  return response


def stable_markdown(text: str) -> str:
  """The Markdown export without its generation timestamp."""
  return '\n'.join(
    line for line in text.splitlines() if not line.startswith('- Exportado:')
  )


def stable_json(body: dict[str, Any]) -> dict[str, Any]:
  return {k: v for k, v in body.items() if k != 'generated_at'}


# 1. Creating and completing a documentary debate --------------------------


def test_a_documentary_debate_runs_with_auto_pauses_until_stopped(
  client: TestClient, settings: Settings, llm: FakeLLM
) -> None:
  debate_id = new_debate(client)
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    snapshot = ws.receive_json()
    assert snapshot['payload']['debate']['status'] == 'created'
    pauses, messages = run_with_auto_pauses(ws, debate_id)

  data = detail(client, debate_id)
  turns = party_turns(data)
  completed = [m for m in messages if m['type'] == 'intervention.completed']
  # One automatic pause after each intervention, each resumed.
  assert pauses >= 1
  assert len(completed) >= pauses
  assert data['debate']['status'] == 'stopped'
  assert data['debate']['config']['pause_after_each_intervention'] is True
  assert {t['speaker_id'] for t in turns} == set(PARTIES)
  # Documentary: every turn retrieved local passages and cites them.
  assert any(t['citations'] for t in turns)
  assert all(c['excerpt'] for t in turns for c in t['citations'])
  # Round 1 closed and verified; the stop cancelled the next one.
  assert data['rounds'][0]['status'] == 'completed'
  assert [v['status'] for v in data['verifications']][:1] == ['completed']
  # Every resume was accepted and stored once.
  stored = rows(
    settings,
    'SELECT command_id, status FROM moderator_commands'
    " WHERE debate_id = ? AND type = 'resume'",
    debate_id,
  )
  assert sorted(stored) == sorted(
    (f'r-{n}', 'accepted') for n in range(1, pauses + 1)
  )
  assert Decimal(data['costs']['total_eur']) > 0
  assert len(llm.requests) > 0


# 2. Reviewing a historical debate -------------------------------------------


def test_a_historical_debate_is_listed_and_read_without_llm_requests(
  client: TestClient, llm: FakeLLM
) -> None:
  debate_id = completed_debate(client)
  other = new_debate(client)
  renamed = client.patch(f'/api/debates/{debate_id}', json={'title': TITLE})
  assert renamed.status_code == 200, renamed.text
  calls = len(llm.requests)

  listing = client.get('/api/debates').json()
  by_status = client.get('/api/debates', params={'status': 'stopped'}).json()
  by_text = client.get(
    '/api/debates', params={'q': 'transporte público 2026'}
  ).json()
  by_party = client.get(
    '/api/debates', params={'party_id': PARTIES, 'sort': 'cost'}
  ).json()
  first = detail(client, debate_id)
  second = detail(client, debate_id)
  challenges = client.get(f'/api/debates/{debate_id}/challenges')
  diagnostics = client.get(f'/api/debates/{debate_id}/diagnostics')

  assert len(llm.requests) == calls
  assert listing['total'] == 2
  assert {i['id'] for i in listing['items']} == {debate_id, other}
  assert [i['id'] for i in by_status['items']] == [debate_id]
  assert [i['id'] for i in by_text['items']] == [debate_id]
  assert by_party['total'] == 2
  [entry] = by_status['items']
  assert entry['title'] == TITLE
  assert entry['question'] == QUESTION
  assert entry['party_ids'] == PARTIES
  assert entry['status'] == 'stopped'
  assert entry['completed_rounds'] >= 1
  assert entry['intervention_count'] == len(first['interventions'])
  assert Decimal(entry['total_cost_eur']) == Decimal(
    first['costs']['total_eur']
  )
  # Read-only: the status never changes and the debate never resumes.
  assert first == second
  assert first['debate']['status'] == 'stopped'
  assert first['debate']['title'] == TITLE
  runner = client.app.state.runner  # type: ignore[attr-defined]
  assert not runner.is_running(debate_id)
  assert challenges.status_code == 200
  assert diagnostics.status_code == 200


# 3. Exporting its transcript and diagnostics --------------------------------


def test_transcript_and_diagnostics_exports_of_a_stopped_debate(
  client: TestClient, llm: FakeLLM
) -> None:
  debate_id = completed_debate(client)
  data = detail(client, debate_id)
  analytics = client.get(f'/api/debates/{debate_id}/analytics').json()
  calls = len(llm.requests)

  markdown = export(client, debate_id, 'markdown')
  body = export(client, debate_id, 'json').json()
  diagnostics = client.get(f'/api/debates/{debate_id}/diagnostics/export')

  assert len(llm.requests) == calls
  assert markdown.headers['content-type'].startswith('text/markdown')
  text = markdown.text
  assert QUESTION in text
  # Every party turn appears, in chronological order.
  position = -1
  for turn in party_turns(data):
    # Each turn is found after the previous one (`index` raises if not).
    position = text.index(turn['content'][:40], position + 1)
  exported = [i['id'] for i in body['timeline']]
  assert exported == [i['id'] for i in data['interventions']]
  assert body['schema_version'] == 1
  assert body['debate']['id'] == debate_id
  assert body['debate']['status'] == 'stopped'
  assert body['disclaimer']
  assert body['sources']
  assert body['external_sources'] == []
  assert body['costs']['total_cost_eur'] == analytics['total_cost_eur']
  assert '## Fuentes externas' not in text
  assert Decimal(analytics['total_cost_eur']) == Decimal(
    data['costs']['total_eur']
  )
  assert diagnostics.status_code == 200, diagnostics.text
  report = diagnostics.json()
  assert report['kind'] == 'agora.debate_diagnostics'
  assert report['debate']['status'] == 'stopped'
  assert report['analytics']['usage']['calls'] == len(report['llm_calls'])
  assert report['analytics']['usage']['calls'] == calls
  commands = {
    e['payload']['type']
    for e in report['events']
    if e['kind'] == 'moderator_command'
  }
  assert {'start', 'resume'} <= commands
  assert report['search_requests'] == []


# 4. Duplicating its configuration -------------------------------------------


def test_duplicating_copies_the_configuration_only(
  client: TestClient, settings: Settings
) -> None:
  debate_id = completed_debate(client, fact_check_enabled=True)
  original = detail(client, debate_id)
  assert original['interventions'] and original['verifications']

  response = client.post(f'/api/debates/{debate_id}/duplicate')

  assert response.status_code == 201, response.text
  copy = response.json()
  assert copy['id'] != debate_id
  assert copy['status'] == 'created'
  assert copy['question'] == original['debate']['question']
  assert copy['party_ids'] == original['debate']['party_ids']
  assert copy['config'] == original['debate']['config']
  assert copy['title'] != TITLE
  copied = detail(client, copy['id'])
  assert copied['interventions'] == []
  assert copied['verifications'] == []
  assert copied['rounds'] == []
  assert copied['costs']['total_eur'] == '0'
  for table in ('interventions', 'round_verifications', 'cost_records'):
    [(count,)] = rows(
      settings, f'SELECT COUNT(*) FROM {table} WHERE debate_id = ?', copy['id']
    )
    assert count == 0, table
  # The original is untouched.
  assert detail(client, debate_id) == original


# 5. Reviewing aggregated analytics ------------------------------------------


def test_analytics_agree_with_the_cost_ledger(
  client: TestClient, settings: Settings, llm: FakeLLM
) -> None:
  first = completed_debate(client)
  second = completed_debate(client)
  idle = new_debate(client)
  calls = len(llm.requests)

  overall = client.get('/api/analytics')
  per_debate = {
    d: client.get(f'/api/debates/{d}/analytics').json()
    for d in (first, second, idle)
  }

  assert len(llm.requests) == calls
  assert overall.status_code == 200, overall.text
  body = overall.json()
  [(ledger_eur, ledger_calls)] = rows(
    settings,
    'SELECT SUM(CAST(cost_eur AS REAL)), COUNT(*) FROM cost_records'
    " WHERE purpose != 'search'",
  )
  assert body['usage']['calls'] == ledger_calls == calls
  assert float(body['usage']['cost_eur']) == pytest.approx(ledger_eur)
  assert body['debates'] == 3
  assert body['completed_debates'] == 2
  assert sum(
    Decimal(a['usage']['cost_eur']) for a in per_debate.values()
  ) == Decimal(body['usage']['cost_eur'])
  assert sum(a['usage']['calls'] for a in per_debate.values()) == calls
  for debate_id, analytics in per_debate.items():
    costs = detail(client, debate_id)['costs']
    assert Decimal(analytics['total_cost_eur']) == Decimal(costs['total_eur'])
    by_role = sum(Decimal(r['cost_eur']) for r in analytics['by_role'])
    assert by_role == Decimal(analytics['total_cost_eur'])
  assert per_debate[idle]['usage']['calls'] == 0
  assert per_debate[first]['search']['requests'] == 0


# 8. Pausing, resuming and verifying debates ---------------------------------


def test_a_moderator_pause_resume_and_round_verification(
  client: TestClient, settings: Settings
) -> None:
  debate_id = new_debate(
    client, pause_after_each_intervention=False, fact_check_enabled=True
  )
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(command('start', 'c-start'))
    read_until(ws, lambda m: m['type'] == 'intervention.completed')
    ack, _ = exchange(ws, command('pause', 'p-1'), until='paused')
    assert ack['type'] == 'command.accepted'
    paused = detail(client, debate_id)
    assert paused['debate']['status'] == 'paused'
    held = len(party_turns(paused))
    # A duplicate pause is answered from the stored command.
    duplicate, _ = exchange(ws, command('pause', 'p-1'))
    assert duplicate['type'] == 'command.accepted'
    exchange(ws, command('resume', 'r-1'), until='running')
    read_until(ws, lambda m: is_status(m, 'stopped'), limit=20_000)

  data = detail(client, debate_id)
  assert data['debate']['status'] == 'stopped'
  # The pause may land after round 1 already ended (parallel openings),
  # so resuming need not add a turn; it must keep every held turn and
  # still verify the round.
  assert len(party_turns(data)) >= held
  [verified] = [v for v in data['verifications'] if v['round_number'] == 1]
  assert verified['status'] == 'completed'
  assert findings(data)
  stored = rows(
    settings,
    'SELECT command_id, type, status FROM moderator_commands'
    ' WHERE debate_id = ? AND command_id IN (?, ?)',
    debate_id,
    'p-1',
    'r-1',
  )
  assert sorted(stored) == [
    ('p-1', 'pause', 'accepted'),
    ('r-1', 'resume', 'accepted'),
  ]
  analytics = client.get(f'/api/debates/{debate_id}/analytics').json()
  assert analytics['verification']['attempts'] >= 1


# 9. Recovering persisted data after a backend restart ----------------------


def test_persisted_data_survives_a_backend_restart(
  tmp_path: Path, llm: FakeLLM
) -> None:
  settings = phase6_settings(tmp_path)
  with TestClient(create_app(settings)) as client:
    debate_id = completed_debate(client)
    client.patch(f'/api/debates/{debate_id}', json={'title': TITLE})
    patched = client.patch(
      '/api/settings', json={'memory_recent_interventions': 4}
    )
    assert patched.status_code == 200, patched.text
    before = {
      'detail': detail(client, debate_id),
      'history': client.get('/api/debates').json(),
      'analytics': client.get(f'/api/debates/{debate_id}/analytics').json(),
      'global': client.get('/api/analytics').json(),
      'markdown': stable_markdown(export(client, debate_id, 'markdown').text),
      'json': stable_json(export(client, debate_id, 'json').json()),
    }
  calls = len(llm.requests)
  # A crash leaves a debate `running` in the same database.
  asyncio.run(leave_a_crashed_debate(settings))

  with TestClient(create_app(settings)) as client:
    after_detail = detail(client, debate_id)
    history = client.get('/api/debates').json()
    analytics = client.get(f'/api/debates/{debate_id}/analytics').json()
    overall = client.get('/api/analytics').json()
    markdown = stable_markdown(export(client, debate_id, 'markdown').text)
    body = stable_json(export(client, debate_id, 'json').json())
    diagnostics = client.get(f'/api/debates/{debate_id}/diagnostics/export')
    entries = {e['key']: e for e in settings_entries(client)}
    defaults = client.get('/api/debates/defaults').json()
    crashed = detail(client, 'crashed')

  assert len(llm.requests) == calls
  assert after_detail == before['detail']
  assert after_detail['debate']['title'] == TITLE
  assert analytics == before['analytics']
  assert markdown == before['markdown']
  assert body == before['json']
  assert diagnostics.status_code == 200
  assert diagnostics.json()['debate']['status'] == 'stopped'
  setting = entries['memory_recent_interventions']
  assert (setting['value'], setting['source']) == (4, 'override')
  assert defaults['memory_recent_interventions'] == 4
  # The crashed debate joins the history as `interrupted`.
  statuses = {i['id']: i['status'] for i in history['items']}
  assert statuses == {debate_id: 'stopped', 'crashed': 'interrupted'}
  assert crashed['debate']['status'] == 'interrupted'
  assert crashed['debate']['status_reason'] == 'server_crash'
  kept = {i['id']: i for i in before['history']['items']}[debate_id]
  assert {i['id']: i for i in history['items']}[debate_id] == kept
  assert overall['debates'] == before['global']['debates'] + 1
  assert Decimal(overall['usage']['cost_eur']) == Decimal(
    before['global']['usage']['cost_eur']
  ) + Decimal('0.002')


def settings_entries(client: TestClient) -> list[dict[str, Any]]:
  response = client.get('/api/settings')
  assert response.status_code == 200, response.text
  body = response.json()
  return [*body['application'], *body['debate_defaults']]
