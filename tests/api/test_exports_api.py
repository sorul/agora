"""`GET /api/debates/{id}/export`: Markdown and JSON exports of ended
debates, built from persisted records only (brief §4)."""

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import create_debate, is_final_status, read_until
from tests.api.test_debate_history import sql
from tests.api.test_documentary_debates import upload_programs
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

  # The export adds the inferred marker of historical citations (flagged
  # `marker_inferred`); everything else equals the REST read model.
  def stored(item: dict[str, Any]) -> dict[str, Any]:
    return {
      **item,
      'citations': [
        {
          **{k: v for k, v in c.items() if k != 'marker_inferred'},
          'marker': None if c.get('marker_inferred') else c['marker'],
        }
        for c in item['citations']
      ],
    }

  assert [stored(i) for i in data['timeline']] == detail['interventions']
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


METADATA = {
  'source_title': 'Programa de movilidad A',
  'effective_date': '2026-03-01',
  'publication_date': '2026-02-01',
  'document_version': 'v2',
}
CITATION_KEYS = {
  'document_id',
  'chunk_id',
  'filename',
  'page',
  'section',
  'excerpt',
  'marker',
}


def run_with_metadata(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, str]:
  """A stopped debate whose `programa_a.txt` carried `METADATA` while it
  was cited; returns the debate and that document."""

  def with_metadata(target: TestClient) -> None:
    upload_programs(target)
    for document in target.get('/api/documents').json():
      if document['filename'] == 'programa_a.txt':
        response = target.patch(
          f'/api/documents/{document["id"]}/metadata', json=METADATA
        )
        assert response.status_code == 200, response.text

  monkeypatch.setattr(
    'tests.api.test_historical_detail.upload_programs', with_metadata
  )
  debate_id = run_complete_debate(client)
  documents = {
    d['filename']: d['id'] for d in client.get('/api/documents').json()
  }
  return debate_id, documents['programa_a.txt']


def test_citations_snapshot_the_document_metadata_when_written(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  debate_id, cited = run_with_metadata(client, monkeypatch)

  rows = sql(
    client,
    'SELECT DISTINCT c.source_title, c.effective_date, c.publication_date,'
    ' c.document_version FROM intervention_citations c'
    ' JOIN interventions i ON i.id = c.intervention_id'
    ' WHERE i.debate_id = ? AND c.document_id = ?',
    (debate_id, cited),
  )

  assert [tuple(r) for r in rows] == [tuple(METADATA.values())]


def test_deleted_sources_keep_their_snapshot_in_the_export(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  debate_id, removed = run_with_metadata(client, monkeypatch)
  assert client.delete(f'/api/documents/{removed}').status_code == 204

  data = export(client, debate_id, 'json').json()

  source = {s['document_id']: s for s in data['sources']}[removed]
  assert source['available'] is False
  assert source['filename'] == 'programa_a.txt'
  assert {k: source[k] for k in METADATA} == METADATA
  markdown = export(client, debate_id, 'markdown').text
  assert (
    'programa_a.txt (documento eliminado) — título: Programa de movilidad A;'
    ' versión: v2; publicación: 2026-02-01; vigencia: 2026-03-01'
  ) in markdown


def test_rest_citations_keep_their_shape(client: TestClient) -> None:
  debate_id = run_complete_debate(client)

  detail = client.get(f'/api/debates/{debate_id}').json()

  citations = [c for i in detail['interventions'] for c in i['citations']]
  assert citations
  assert all(set(c) == CITATION_KEYS for c in citations)


def test_markdown_total_includes_search_costs(
  client: TestClient, stopped: str
) -> None:
  sql(
    client,
    'INSERT INTO cost_records (debate_id, agent_id, round_number, purpose,'
    ' model, prompt_tokens, completion_tokens, cost_eur, estimated,'
    ' pricing_source, created_at, call_id, accounting_status) VALUES (?, ?,'
    " 1, 'search', 'fake/search', 0, 0, '0.0045', 0, 'fake_search',"
    " '2026-01-01T00:00:00+00:00', ?, 'actual')",
    (stopped, 'fact_checker', 's' * 32),
  )
  analytics = client.get(f'/api/debates/{stopped}/analytics').json()

  markdown = export(client, stopped, 'markdown').text

  assert f'- Coste total: {analytics["total_cost_eur"]} €' in markdown
  assert (
    f'- Coste de los modelos de lenguaje: {analytics["usage"]["cost_eur"]} €'
  ) in markdown
  assert '- Búsquedas web: 1 peticiones (fallidas o canceladas: 0),' in (
    markdown
  )
  assert '| search |' in markdown


def test_exports_map_each_citation_to_its_marker(
  client: TestClient, stopped: str
) -> None:
  # Brief §10: a stored marker is exported as is; historical rows (no
  # marker stored) get the one the content implies, flagged. New debates
  # store every marker, so the other rows are made historical here.
  (intervention_id,) = sql(
    client,
    'SELECT c.intervention_id FROM intervention_citations c'
    ' JOIN interventions i ON i.id = c.intervention_id'
    ' WHERE i.debate_id = ? ORDER BY i.sequence, c.position LIMIT 1',
    (stopped,),
  )[0]
  stored_markers = sql(
    client,
    'SELECT c.marker FROM intervention_citations c'
    ' JOIN interventions i ON i.id = c.intervention_id'
    ' WHERE i.debate_id = ?',
    (stopped,),
  )
  assert stored_markers
  assert all(re.fullmatch(r'F\d+', m) for (m,) in stored_markers)
  sql(
    client,
    "UPDATE intervention_citations SET marker = 'F7'"
    ' WHERE intervention_id = ? AND position = 0',
    (intervention_id,),
  )
  sql(
    client,
    'UPDATE intervention_citations SET marker = NULL'
    ' WHERE intervention_id != ?',
    (intervention_id,),
  )

  data = export(client, stopped, 'json').json()
  markdown = export(client, stopped, 'markdown').text

  items = {i['id']: i for i in data['timeline']}
  stored = items[intervention_id]['citations'][0]
  assert (stored['marker'], stored['marker_inferred']) == ('F7', False)
  assert f'- [F7] {stored["filename"]}' in markdown
  others = [
    c
    for i in data['timeline']
    if i['id'] != intervention_id
    for c in i['citations']
  ]
  assert others
  for c in others:
    assert c['marker'] is None or c['marker_inferred'] is True
    if c['marker'] is not None:
      assert f'- [{c["marker"]}] ' in markdown
  assert 'marcador deducido' in markdown or all(
    c['marker'] is None for c in others
  )
  # The spoken content keeps its markers.
  assert any('[F' in i['content'] for i in data['timeline'])
