from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api.routes.debates import NO_INDEXED_DOCUMENTS
from tests.api.helpers import (
  PARTY_IDS,
  create_debate,
  ensure_indexed_document,
  is_final_status,
  read_until,
)


def test_parties_lists_the_catalog(client: TestClient) -> None:
  response = client.get('/api/parties')

  assert response.status_code == 200
  parties = response.json()
  assert {p['id'] for p in parties} == set(PARTY_IDS)
  first = parties[0]
  assert first['is_fictional'] is False
  assert set(first['spokesperson']) == {
    'id',
    'display_name',
    'communication_style',
    'rhetorical_traits',
  }


def test_defaults_expose_the_debate_config(client: TestClient) -> None:
  assert client.get('/api/debates/defaults').json() == {
    'max_words_per_intervention': 300,
    'max_cost_eur': '1',
    'web_search_enabled': False,
    'memory_recent_interventions': 10,
    'memory_summary_enabled': True,
    'fact_check_enabled': True,
    'model': 'fake/debate',
    'parallel_openings': True,
    'pause_after_each_intervention': True,
    'max_budget_cap_eur': '100',
    'web_search_available': False,
  }


def test_create_debate_returns_it_with_its_config(client: TestClient) -> None:
  ensure_indexed_document(client)
  response = client.post(
    '/api/debates',
    json={
      'question': '  ¿Qué hacemos con la vivienda?  ',
      'party_ids': PARTY_IDS[:2],
      'config': {'max_cost_eur': '0.5'},
    },
  )

  assert response.status_code == 201
  body = response.json()
  assert body['question'] == '¿Qué hacemos con la vivienda?'
  assert body['party_ids'] == PARTY_IDS[:2]
  assert body['status'] == 'created'
  assert 'rounds' not in body['config']
  assert 'max_interventions_per_round' not in body['config']
  assert body['config']['max_cost_eur'] == '0.5'
  assert body['config']['max_words_per_intervention'] == 300


@pytest.mark.parametrize(
  'body',
  [
    {'question': 'Tema', 'party_ids': PARTY_IDS[:1]},
    {'question': 'Tema', 'party_ids': [PARTY_IDS[0], PARTY_IDS[0]]},
    {'question': 'Tema', 'party_ids': [PARTY_IDS[0], 'desconocido']},
    {'question': '   ', 'party_ids': PARTY_IDS[:2]},
    # The round and turn limits were removed: the moderator ends rounds.
    {'question': 'Tema', 'party_ids': PARTY_IDS[:2], 'config': {'rounds': 2}},
    {
      'question': 'Tema',
      'party_ids': PARTY_IDS[:2],
      'config': {'max_interventions_per_round': 4},
    },
    {
      'question': 'Tema',
      'party_ids': PARTY_IDS[:2],
      'config': {'max_words_per_intervention': 5},
    },
    {
      'question': 'Tema',
      'party_ids': PARTY_IDS[:2],
      'config': {'max_cost_eur': '0'},
    },
    {
      'question': 'Tema',
      'party_ids': PARTY_IDS[:2],
      'config': {'web_search_enabled': True},
    },
    {
      'question': 'Tema',
      'party_ids': PARTY_IDS[:2],
      'config': {'grounding_mode': 'simulation'},
    },
    {'question': 'Tema', 'party_ids': PARTY_IDS[:2], 'config': {'x': 1}},
  ],
)
def test_invalid_debates_are_rejected(
  client: TestClient, body: dict[str, Any]
) -> None:
  assert client.post('/api/debates', json=body).status_code == 422


def test_unknown_debate_is_404(client: TestClient) -> None:
  assert client.get('/api/debates/nope').status_code == 404


def test_debate_detail_after_a_run(client: TestClient) -> None:
  debate_id = create_debate(client)
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start'})
    read_until(ws, is_final_status)

  body = client.get(f'/api/debates/{debate_id}').json()

  assert body['debate']['status'] == 'stopped'
  assert [p['id'] for p in body['participants']] == PARTY_IDS[:3]
  assert [r['status'] for r in body['rounds']] == ['completed', 'cancelled']
  interventions = body['interventions']
  assert len(interventions) >= 3
  assert [i['sequence'] for i in interventions] == list(
    range(1, len(interventions) + 1)
  )
  # Only the reference document is indexed, so only it can be cited.
  assert all(
    c['filename'] == 'referencia.txt'
    for i in interventions
    for c in i['citations']
  )
  costs = body['costs']
  assert costs['total_eur'] == '0'
  assert set(costs['by_agent']) == {*PARTY_IDS[:3], 'fact_checker'}
  assert costs['max_cost_eur'] == '1'
  assert costs['remaining_eur'] == '1'
  assert costs['actual_eur'] == '0'
  assert costs['estimated_eur'] == '0'
  assert costs['has_incomplete'] is False


def test_debates_require_an_indexed_document(client: TestClient) -> None:
  response = client.post(
    '/api/debates',
    json={'question': '¿Vivienda?', 'party_ids': PARTY_IDS[:2]},
  )

  assert response.status_code == 422
  [error] = response.json()['detail']
  assert error['loc'] == ['body', 'config']
  assert error['msg'] == NO_INDEXED_DOCUMENTS


def test_grounding_mode_is_no_longer_accepted(client: TestClient) -> None:
  # Simulation mode was removed: the field is an unknown config key.
  ensure_indexed_document(client)
  for mode in ('simulation', 'documentary'):
    response = client.post(
      '/api/debates',
      json={
        'question': '¿Vivienda?',
        'party_ids': PARTY_IDS[:2],
        'config': {'grounding_mode': mode},
      },
    )

    assert response.status_code == 422
    [error] = response.json()['detail']
    assert error['loc'] == ['body', 'config', 'grounding_mode']
    assert error['type'] == 'extra_forbidden'


def test_created_debates_have_no_grounding_mode(client: TestClient) -> None:
  debate_id = create_debate(client)

  body = client.get(f'/api/debates/{debate_id}').json()

  assert 'grounding_mode' not in body['debate']['config']
  assert 'grounding_modes' not in client.get('/api/debates/defaults').json()


def test_new_debates_pause_after_each_intervention_by_default(
  client: TestClient,
) -> None:
  ensure_indexed_document(client)

  def create(config: dict[str, object]) -> bool:
    response = client.post(
      '/api/debates',
      json={
        'question': '¿Vivienda?',
        'party_ids': PARTY_IDS[:2],
        'config': config,
      },
    )
    assert response.status_code == 201
    return bool(response.json()['config']['pause_after_each_intervention'])

  assert create({}) is True
  assert create({'pause_after_each_intervention': False}) is False
