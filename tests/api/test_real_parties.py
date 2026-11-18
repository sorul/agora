"""Production catalog of real parties over the REST API."""

from typing import Any

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from agora.personas.seed import load_fictional_personas
from tests.api.helpers import create_debate, is_final_status, read_until
from tests.knowledge.fixtures import pdf_bytes

REAL_IDS = [
  'psoe',
  'pp',
  'podemos',
  'frente_amplio',
  'vox',
  'salf',
  'democracia21',
]
FICTIONAL_IDS = [p.party.id for p in load_fictional_personas()]


def test_parties_list_the_real_catalog_in_order(
  real_client: TestClient,
) -> None:
  parties = real_client.get('/api/parties').json()

  assert [(p['id'], p['name'], p['acronym'], p['color']) for p in parties] == [
    ('psoe', 'PSOE', 'PSOE', '#E30613'),
    ('pp', 'PP', 'PP', '#0056A6'),
    ('podemos', 'Podemos', 'PODEMOS', '#6E2C91'),
    ('frente_amplio', 'Frente Amplio', 'FA', '#E75480'),
    ('vox', 'Vox', 'VOX', '#63BE21'),
    ('salf', 'SALF', 'SALF', '#795548'),
    ('democracia21', 'Democracia 21', 'D21', '#F4C430'),
  ]
  for party in parties:
    assert party['is_fictional'] is False
    assert party['spokesperson']['id'] == f'portavoz-{party["id"]}'
    assert party['spokesperson']['display_name'] == party['name']


def test_any_subset_of_real_parties_creates_a_debate(
  real_client: TestClient,
) -> None:
  for subset in (REAL_IDS[:2], ['democracia21', 'vox'], REAL_IDS):
    debate_id = create_debate(real_client, party_ids=subset)
    detail = real_client.get(f'/api/debates/{debate_id}').json()
    assert [p['id'] for p in detail['participants']] == subset
    assert all(p['color'].startswith('#') for p in detail['participants'])


def test_debate_needs_two_active_catalog_parties(
  real_client: TestClient,
) -> None:
  def create(party_ids: list[str]) -> tuple[int, str]:
    response = real_client.post(
      '/api/debates', json={'question': '¿Vivienda?', 'party_ids': party_ids}
    )
    return response.status_code, response.text

  assert create(['psoe'])[0] == 422
  # Never seeded under the real catalog, so it is simply unknown here.
  status, body = create(['psoe', FICTIONAL_IDS[0]])
  assert status == 422
  assert f'Partido desconocido: {FICTIONAL_IDS[0]}' in body
  status, body = create(['psoe', 'inventado'])
  assert status == 422
  assert 'Partido desconocido: inventado' in body


def test_real_debate_runs_with_the_fake_llm(real_client: TestClient) -> None:
  debate_id = create_debate(real_client, party_ids=['psoe', 'democracia21'])

  with real_client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.send_json({'type': 'start'})
    messages = read_until(ws, is_final_status)

  assert messages[-1]['payload']['status'] == 'finished'
  speakers = {
    i['speaker_id']
    for i in real_client.get(f'/api/debates/{debate_id}').json()[
      'interventions'
    ]
  }
  assert speakers == {'psoe', 'democracia21'}


def test_document_party_must_belong_to_the_active_catalog(
  real_client: TestClient,
) -> None:
  def upload(party_id: str) -> int:
    return real_client.post(
      '/api/documents',
      files={'file': ('programa.txt', b'Texto del programa.')},
      data={'party_id': party_id},
    ).status_code

  assert upload(FICTIONAL_IDS[0]) == 422
  assert upload('inventado') == 422
  assert upload('psoe') == 201


def test_historical_fictional_debates_survive_the_real_catalog(
  settings: Settings, real_settings: Settings
) -> None:
  with TestClient(create_app(settings)) as fictional:
    debate_id = create_debate(fictional, party_ids=FICTIONAL_IDS[:2])
    with fictional.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.send_json({'type': 'start'})
      read_until(ws, is_final_status)
    before = fictional.get(f'/api/debates/{debate_id}').json()

  with TestClient(create_app(real_settings)) as real:
    listed = real.get('/api/parties').json()
    after = real.get(f'/api/debates/{debate_id}').json()
    stored_but_inactive = real.post(
      '/api/debates',
      json={'question': '¿Otra vez?', 'party_ids': FICTIONAL_IDS[:2]},
    )
    upload = real.post(
      '/api/documents',
      files={'file': ('programa.txt', b'Texto del programa.')},
      data={'party_id': FICTIONAL_IDS[0]},
    )

  assert [p['id'] for p in listed] == REAL_IDS
  # Status may change at shutdown; participants and transcript must not.
  assert after['participants'] == before['participants']
  assert after['interventions'] == before['interventions']
  assert [p['id'] for p in after['participants']] == FICTIONAL_IDS[:2]
  assert all(p['is_fictional'] for p in after['participants'])
  assert after['interventions']
  for response in (stored_but_inactive, upload):
    assert response.status_code == 422
    assert response.json()['detail'][0]['msg'] == (
      f'Partido no disponible en el catálogo activo: {FICTIONAL_IDS[0]}'
    )

  # Switching back still lists the fictional parties: none were deleted.
  with TestClient(create_app(settings)) as again:
    assert [p['id'] for p in again.get('/api/parties').json()] == (
      FICTIONAL_IDS
    )


def test_documents_are_associated_only_through_party_id(
  real_client: TestClient,
) -> None:
  def upload(name: str, text: str, **form: str) -> dict[str, Any]:
    response = real_client.post(
      '/api/documents',
      files={'file': (name, pdf_bytes([text]))},
      data=form,
    )
    assert response.status_code == 201, response.text
    return dict(response.json()['document'])

  unassigned = upload('programa_psoe.pdf', 'Vivienda y alquiler.')
  assigned = upload('programa.pdf', 'Empleo y jornada.', party_id='psoe')

  assert unassigned['party_id'] is None
  assert unassigned['source_type'] == 'reference'
  assert assigned['party_id'] == 'psoe'
  assert assigned['source_type'] == 'party_program'
