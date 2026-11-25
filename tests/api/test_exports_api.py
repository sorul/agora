"""`GET /api/debates/{id}/export`: Markdown and JSON exports of ended
debates, built from persisted records only (brief §4)."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import create_debate, is_final_status, read_until
from tests.api.test_historical_detail import LLMSpy, run_complete_debate

DISCLAIMER = (
  'Portavoces simulados: sus intervenciones no son posiciones oficiales '
  'de los partidos.'
)
HEADINGS = [
  '## Configuración',
  '## Partidos participantes',
  '## Modelos utilizados',
  '## Transcripción',
  '## Retos y respuestas',
  '## Verificación de hechos',
  '## Correcciones',
  '## Contradicciones sin resolver',
  '## Fuentes',
  '## Uso de tokens y costes',
  '## Marcas de tiempo',
]
FAKE_KEY = 'sk-test-SECRET-0123456789'


def export(client: TestClient, debate_id: str, fmt: str) -> Any:
  return client.get(f'/api/debates/{debate_id}/export', params={'format': fmt})


@pytest.fixture
def stopped(client: TestClient) -> str:
  return run_complete_debate(client)


def test_markdown_export_is_chronological_with_spanish_headings(
  client: TestClient, stopped: str
) -> None:
  client.patch(f'/api/debates/{stopped}', json={'title': 'Metro: ¿sí/no?'})

  response = export(client, stopped, 'markdown')

  assert response.status_code == 200
  assert response.headers['content-type'].startswith('text/markdown')
  assert response.headers['content-disposition'] == (
    'attachment; filename="metro-si-no.md"'
  )
  text = response.text
  assert text.startswith('# Metro: ¿sí/no?\n')
  assert DISCLAIMER in text
  positions = [text.index(h) for h in HEADINGS]
  assert positions == sorted(positions)
  # Every intervention, in the order of the debate.
  transcript = text[text.index('## Transcripción') :]
  cursor = 0
  detail = client.get(f'/api/debates/{stopped}').json()
  for intervention in detail['interventions']:
    snippet = intervention['content'].strip().splitlines()[0][:40]
    cursor = transcript.index(snippet, cursor)
  assert '¿Cuánto costaría?' in transcript
  assert 'Movilidad rural' in transcript


def test_json_export_uses_english_identifiers_and_a_schema_version(
  client: TestClient, stopped: str
) -> None:
  response = export(client, stopped, 'json')

  assert response.status_code == 200
  assert response.headers['content-type'].startswith('application/json')
  assert response.headers['content-disposition'].endswith('.json"')
  data = response.json()
  assert data['schema_version'] == 1
  assert DISCLAIMER in data['disclaimer']
  assert set(data) >= {
    'debate',
    'parties',
    'models',
    'rounds',
    'timeline',
    'challenges',
    'directed_questions',
    'budget_changes',
    'verifications',
    'corrections',
    'unresolved_contradictions',
    'sources',
    'costs',
    'timestamps',
    'generated_at',
  }
  detail = client.get(f'/api/debates/{stopped}').json()
  assert data['debate']['status'] == 'stopped'
  assert data['debate']['config'] == detail['debate']['config']
  assert data['timeline'] == detail['interventions']
  sequences = [i['sequence'] for i in data['timeline']]
  assert sequences == sorted(sequences)
  assert {p['id'] for p in data['parties']} == set(
    detail['debate']['party_ids']
  )
  roles = {m['role'] for m in data['models']}
  assert 'intervention' in roles
  assert all(m['model'] for m in data['models'])
  assert data['verifications'] == detail['verifications']
  assert data['timestamps']['created_at'] == detail['debate']['created_at']


def test_export_costs_equal_the_analytics(
  client: TestClient, stopped: str
) -> None:
  data = export(client, stopped, 'json').json()
  analytics = client.get(f'/api/debates/{stopped}/analytics').json()

  assert data['costs'] == analytics
  markdown = export(client, stopped, 'markdown').text
  assert f'{analytics["usage"]["cost_eur"]} €' in markdown


def test_exporting_makes_no_llm_request_and_never_resumes(
  client: TestClient, stopped: str, monkeypatch: pytest.MonkeyPatch
) -> None:
  spy = LLMSpy(monkeypatch)

  for fmt in ('markdown', 'json'):
    assert export(client, stopped, fmt).status_code == 200

  assert spy.calls == 0
  status = client.get(f'/api/debates/{stopped}').json()['debate']['status']
  assert status == 'stopped'


def test_citations_stay_traceable_after_the_document_is_deleted(
  client: TestClient, stopped: str
) -> None:
  before = export(client, stopped, 'json').json()
  documents = {
    d['filename']: d['id'] for d in client.get('/api/documents').json()
  }
  removed = documents['programa_a.txt']
  assert client.delete(f'/api/documents/{removed}').status_code == 204

  after = export(client, stopped, 'json').json()

  assert after['timeline'] == before['timeline']
  cited = [
    c
    for i in after['timeline']
    for c in i['citations']
    if c['document_id'] == removed
  ]
  assert cited and all(c['excerpt'] and c['filename'] for c in cited)
  sources = {s['document_id']: s for s in after['sources']}
  assert sources[removed]['available'] is False
  assert sources[removed]['filename'] == 'programa_a.txt'
  kept = documents['programa_b.md']
  assert sources[kept]['available'] is True
  markdown = export(client, stopped, 'markdown').text
  assert 'programa_a.txt (documento eliminado)' in markdown


def test_export_never_contains_secrets(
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
    bodies = [export(client, debate_id, f).text for f in ('markdown', 'json')]

  for body in bodies:
    assert FAKE_KEY not in body
    assert 'private-data-dir' not in body


@pytest.mark.parametrize('fmt', ['markdown', 'json'])
def test_export_refuses_debates_that_have_not_ended(
  client: TestClient, fmt: str
) -> None:
  created = create_debate(client)
  paused = create_debate(client, pause_after_each_intervention=True)
  with client.websocket_connect(f'/ws/debates/{paused}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start'})
    read_until(ws, is_final_status)

  for debate_id in (created, paused):
    response = export(client, debate_id, fmt)
    assert response.status_code == 409
    assert response.json()['detail'] == (
      'El debate no ha terminado: detenlo antes de exportarlo.'
    )


def test_export_of_an_unknown_debate_is_404(client: TestClient) -> None:
  response = export(client, 'nope', 'json')

  assert response.status_code == 404
  assert response.json()['detail'] == 'Debate no encontrado.'


def test_export_rejects_an_unknown_format(
  client: TestClient, stopped: str
) -> None:
  assert export(client, stopped, 'pdf').status_code == 422
