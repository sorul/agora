from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.api.helpers import (
  PARTY_IDS,
  create_debate,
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
    'grounding_mode': 'documentary',
    'memory_recent_interventions': 10,
    'fact_check_enabled': True,
    'model': 'fake/debate',
    'parallel_openings': True,
    'pause_after_each_intervention': True,
    'grounding_modes': ['simulation', 'documentary'],
    'max_budget_cap_eur': '100',
  }


def test_create_debate_returns_it_with_its_config(client: TestClient) -> None:
  response = client.post(
    '/api/debates',
    json={
      'question': '  ¿Qué hacemos con la vivienda?  ',
      'party_ids': PARTY_IDS[:2],
      'config': {
        'max_cost_eur': '0.5',
        'grounding_mode': 'simulation',
      },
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
      'config': {'grounding_mode': 'documental'},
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
  assert all(i['citations'] == [] for i in interventions)
  costs = body['costs']
  assert costs['total_eur'] == '0'
  assert set(costs['by_agent']) == set(PARTY_IDS[:3])
  assert costs['max_cost_eur'] == '1'
  assert costs['remaining_eur'] == '1'
  assert costs['actual_eur'] == '0'
  assert costs['estimated_eur'] == '0'
  assert costs['has_incomplete'] is False


def test_new_debates_default_to_documentary_without_documents(
  client: TestClient,
) -> None:
  response = client.post(
    '/api/debates',
    json={'question': '¿Vivienda?', 'party_ids': PARTY_IDS[:2]},
  )

  assert response.status_code == 422
  assert response.json()['detail'][0]['loc'] == [
    'body',
    'config',
    'grounding_mode',
  ]


def test_simulation_is_still_selectable_explicitly(
  client: TestClient,
) -> None:
  response = client.post(
    '/api/debates',
    json={
      'question': '¿Vivienda?',
      'party_ids': PARTY_IDS[:2],
      'config': {'grounding_mode': 'simulation'},
    },
  )

  assert response.status_code == 201
  assert response.json()['config']['grounding_mode'] == 'simulation'


def test_new_debates_pause_after_each_intervention_by_default(
  client: TestClient,
) -> None:
  def create(config: dict[str, object]) -> bool:
    response = client.post(
      '/api/debates',
      json={
        'question': '¿Vivienda?',
        'party_ids': PARTY_IDS[:2],
        'config': {'grounding_mode': 'simulation', **config},
      },
    )
    assert response.status_code == 201
    return bool(response.json()['config']['pause_after_each_intervention'])

  assert create({}) is True
  assert create({'pause_after_each_intervention': False}) is False
