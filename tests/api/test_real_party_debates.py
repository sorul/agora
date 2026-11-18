"""Real-party debates end to end over REST and WebSocket (FakeLLM and the
hashing embedder; no network, no API credentials)."""

import re
from typing import Any

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import create_debate, is_final_status, read_until

PARTY_IDS = ['psoe', 'vox', 'democracia21']
NAMES = {'psoe': 'PSOE', 'vox': 'Vox', 'democracia21': 'Democracia 21'}
HANDLES = {'PSOE': 'psoe', 'VOX': 'vox', 'D21': 'democracia21'}
NO_OWN_DOCUMENTS = 'No consta documentación de mi partido sobre este punto.'
MENTION = re.compile(r'(?<![\w@])@([A-Z][A-Z0-9]{1,9})(?!\w)')

# `democracia21` has no document on purpose.
DOCUMENTS: list[tuple[str, str, dict[str, str]]] = [
  (
    'programa_psoe.txt',
    'Transporte público: ampliaremos la red de cercanías y mejoraremos '
    'el transporte público en las ciudades medianas.',
    {'party_id': 'psoe'},
  ),
  (
    'programa_vox.txt',
    'Transporte público: rebajaremos impuestos al combustible y '
    'mejoraremos las carreteras además del transporte público.',
    {'party_id': 'vox'},
  ),
  (
    'informe_vivienda.txt',
    'Informe de referencia: cómo mejorar el transporte público, su '
    'frecuencia, su precio y su cobertura territorial.',
    {},
  ),
]


def upload_documents(client: TestClient) -> list[dict[str, Any]]:
  uploaded = []
  for name, text, form in DOCUMENTS:
    response = client.post(
      '/api/documents', files={'file': (name, text.encode())}, data=form
    )
    assert response.status_code == 201, response.text
    assert response.json()['document']['status'] == 'indexed'
    uploaded.append(dict(response.json()['document']))
  return uploaded


def run(client: TestClient, debate_id: str) -> list[dict[str, Any]]:
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start'})
    messages = read_until(ws, is_final_status)
  assert messages[-1]['payload']['status'] == 'finished'
  return messages


def events(messages: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
  return [m['payload'] for m in messages if m['type'] == kind]


def test_documentary_real_party_debate_end_to_end(
  real_settings: Settings,
) -> None:
  with TestClient(create_app(real_settings)) as client:
    documents = upload_documents(client)
    debate_id = create_debate(
      client,
      party_ids=PARTY_IDS,
      grounding_mode='documentary',
      rounds=2,
      max_words_per_intervention=80,
    )
    messages = run(client, debate_id)
    before = client.get(f'/api/debates/{debate_id}').json()
    chunks = {
      c['chunk_id']: client.get(
        f'/api/documents/{c["document_id"]}/chunks/{c["chunk_id"]}'
      )
      for i in before['interventions']
      for c in i['citations']
    }

  assert [d['party_id'] for d in documents] == ['psoe', 'vox', None]
  assert [d['source_type'] for d in documents] == [
    'party_program',
    'party_program',
    'reference',
  ]

  # Public speaker identity is the party name.
  for started in events(messages, 'intervention.started'):
    assert started['display_name'] == NAMES[started['party_id']]
  participants = before['participants']
  assert [p['id'] for p in participants] == PARTY_IDS
  for party in participants:
    assert party['spokesperson']['display_name'] == party['name']
    assert re.fullmatch(r'#[0-9A-F]{6}', party['color'])

  completed = [
    p['intervention'] for p in events(messages, 'intervention.completed')
  ]
  stored = before['interventions']
  assert [i['id'] for i in stored] == [c['id'] for c in completed]
  assert {i['speaker_id'] for i in stored} == set(PARTY_IDS)
  for intervention in stored:
    assert intervention['evidence_status'] in (
      'supported',
      'unsupported',
      'no_evidence',
    )
  assert chunks
  for citation_chunk in chunks.values():
    assert citation_chunk.status_code == 200

  # The party without documents acknowledges it explicitly, and every
  # argument stays labelled as hypothetical.
  d21 = [i for i in stored if i['speaker_id'] == 'democracia21']
  assert d21
  assert all(NO_OWN_DOCUMENTS in i['content'] for i in d21)
  assert all('[hipotético]' in i['content'] for i in stored)

  # Dynamic interpellations name participants by handle and are routed.
  interpellations = [i for i in stored if MENTION.search(i['content'])]
  assert interpellations
  for intervention in interpellations:
    named = {HANDLES[h] for h in MENTION.findall(intervention['content'])} - {
      intervention['speaker_id']
    }
    assert set(intervention['addressed_to']) == named

  costs = before['costs']
  assert costs['max_cost_eur']
  assert set(costs['by_agent']) >= set(PARTY_IDS)
  assert costs['total_eur'] == costs['actual_eur']

  # Restart: status, participants (with colors) and citations persist.
  with TestClient(create_app(real_settings)) as restarted:
    after = restarted.get(f'/api/debates/{debate_id}').json()
    first = next(c for i in after['interventions'] for c in i['citations'])
    chunk = restarted.get(
      f'/api/documents/{first["document_id"]}/chunks/{first["chunk_id"]}'
    )

  assert after['debate']['status'] == 'finished'
  assert after['participants'] == participants
  assert after['interventions'] == stored
  assert chunk.status_code == 200


def test_simulation_real_party_debate_is_hypothetical(
  real_client: TestClient,
) -> None:
  debate_id = create_debate(
    real_client,
    party_ids=['pp', 'podemos', 'frente_amplio', 'salf'],
    max_words_per_intervention=60,
  )

  run(real_client, debate_id)
  detail = real_client.get(f'/api/debates/{debate_id}').json()

  assert detail['debate']['status'] == 'finished'
  stored = detail['interventions']
  assert {i['speaker_id'] for i in stored} == {
    'pp',
    'podemos',
    'frente_amplio',
    'salf',
  }
  for intervention in stored:
    assert '[hipotético]' in intervention['content']
    assert intervention['citations'] == []
    assert intervention['evidence_status'] is None
