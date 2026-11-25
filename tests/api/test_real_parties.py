"""The single catalog of real parties over the REST API."""

import asyncio
from typing import Any

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from agora.debate.models import Debate, DebateConfig
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.personas.models import Party, Spokesperson
from agora.personas.seed import seed_personas
from tests.api.helpers import (
  create_debate,
  ensure_indexed_document,
  is_final_status,
  read_until,
)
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


def test_parties_list_the_real_catalog_in_order(
  client: TestClient,
) -> None:
  parties = client.get('/api/parties').json()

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
  client: TestClient,
) -> None:
  for subset in (REAL_IDS[:2], ['democracia21', 'vox'], REAL_IDS):
    debate_id = create_debate(client, party_ids=subset)
    detail = client.get(f'/api/debates/{debate_id}').json()
    assert [p['id'] for p in detail['participants']] == subset
    assert all(p['color'].startswith('#') for p in detail['participants'])


def test_debate_needs_two_catalog_parties(
  client: TestClient,
) -> None:
  ensure_indexed_document(client)

  def create(party_ids: list[str]) -> tuple[int, str]:
    response = client.post(
      '/api/debates',
      json={
        'question': '¿Vivienda?',
        'party_ids': party_ids,
        'config': {
          'pause_after_each_intervention': False,
        },
      },
    )
    return response.status_code, response.text

  assert create(['psoe'])[0] == 422
  # Fictional test parties no longer exist, so they are simply unknown.
  status, body = create(['psoe', 'pfn'])
  assert status == 422
  assert 'Partido desconocido: pfn' in body
  status, body = create(['psoe', 'inventado'])
  assert status == 422
  assert 'Partido desconocido: inventado' in body


def test_real_debate_runs_with_the_fake_llm(client: TestClient) -> None:
  debate_id = create_debate(client, party_ids=['psoe', 'democracia21'])

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.send_json({'type': 'start'})
    messages = read_until(ws, is_final_status)

  assert messages[-1]['payload']['status'] == 'stopped'
  speakers = {
    i['speaker_id']
    for i in client.get(f'/api/debates/{debate_id}').json()['interventions']
  }
  assert speakers == {'psoe', 'democracia21'}


def test_document_party_must_belong_to_the_catalog(
  client: TestClient,
) -> None:
  def upload(party_id: str) -> int:
    return client.post(
      '/api/documents',
      files={'file': ('programa.txt', b'Texto del programa.')},
      data={'party_id': party_id},
    ).status_code

  assert upload('pfn') == 422
  assert upload('inventado') == 422
  assert upload('psoe') == 201


LEGACY = Party(id='pfn', name='Partido Ficticio', acronym='PFN')
LEGACY_SPOKESPERSON = Spokesperson(
  id='sp-pfn',
  party_id='pfn',
  display_name='Aurora Vega',
  communication_style='Didáctica.',
)


async def store_a_legacy_debate(settings: Settings) -> None:
  """A debate stored before the single real catalog, with a fictional
  party that is no longer offered (inserted bypassing API validation)."""
  conn = await open_database(settings.database_path)
  try:
    await apply_migrations(conn)
    personas = SqlitePersonaRepository(conn)
    await seed_personas(personas)
    await personas.upsert_party(LEGACY)
    await personas.upsert_spokesperson(LEGACY_SPOKESPERSON)
    await SqliteDebateRepository(conn).add(
      Debate(
        id='legacy',
        topic='¿Transporte?',
        party_ids=('pfn', 'psoe'),
        config=DebateConfig(max_words_per_intervention=20),
      )
    )
  finally:
    await conn.close()


def test_historical_debates_with_legacy_parties_survive(
  settings: Settings,
) -> None:
  asyncio.run(store_a_legacy_debate(settings))

  with TestClient(create_app(settings)) as client:
    listed = client.get('/api/parties').json()
    detail = client.get('/api/debates/legacy')
    ensure_indexed_document(client)
    stored_but_inactive = client.post(
      '/api/debates',
      json={
        'question': '¿Otra vez?',
        'party_ids': ['pfn', 'psoe'],
        'config': {
          'pause_after_each_intervention': False,
        },
      },
    )
    upload = client.post(
      '/api/documents',
      files={'file': ('programa.txt', b'Texto del programa.')},
      data={'party_id': 'pfn'},
    )

  assert [p['id'] for p in listed] == REAL_IDS
  assert detail.status_code == 200
  participants = detail.json()['participants']
  assert [p['id'] for p in participants] == ['pfn', 'psoe']
  assert participants[0]['is_fictional'] is True
  assert participants[0]['spokesperson']['display_name'] == 'Aurora Vega'
  assert participants[1]['is_fictional'] is False
  for response in (stored_but_inactive, upload):
    assert response.status_code == 422
    assert response.json()['detail'][0]['msg'] == 'Partido no disponible: pfn'

  # Restarting never deletes the legacy rows.
  with TestClient(create_app(settings)) as again:
    assert again.get('/api/debates/legacy').status_code == 200
    assert [p['id'] for p in again.get('/api/parties').json()] == REAL_IDS


def test_documents_are_associated_only_through_party_id(
  client: TestClient,
) -> None:
  def upload(name: str, text: str, **form: str) -> dict[str, Any]:
    response = client.post(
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
