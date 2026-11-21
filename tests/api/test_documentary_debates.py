"""Documentary debates end to end over REST and WebSocket (FakeLLM and the
hashing embedder; no network)."""

from typing import Any

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import (
  PARTY_IDS,
  create_debate,
  is_final_status,
  read_until,
)

PROGRAMS = {
  'programa_a.txt': (
    PARTY_IDS[0],
    'Transporte público: ampliaremos el metro y bajaremos el precio del '
    'abono de transporte para jóvenes.',
  ),
  'programa_b.md': (
    PARTY_IDS[1],
    '# Movilidad\n\nRechazamos ampliar el metro; el transporte público '
    'debe priorizar autobuses eléctricos de bajo coste.',
  ),
}


def upload_programs(client: TestClient) -> None:
  for name, (party_id, text) in PROGRAMS.items():
    response = client.post(
      '/api/documents',
      files={'file': (name, text.encode())},
      data={'party_id': party_id},
    )
    assert response.status_code == 201, response.text
    assert response.json()['document']['status'] == 'indexed'


def run_debate(client: TestClient, debate_id: str) -> list[dict[str, Any]]:
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start'})
    messages = read_until(ws, is_final_status)
  assert messages[-1]['payload']['status'] == 'stopped'
  return messages


def create_documentary(client: TestClient) -> str:
  return create_debate(
    client,
    party_ids=PARTY_IDS[:2],
    grounding_mode='documentary',
    max_words_per_intervention=60,
  )


def test_documentary_debate_cites_resolvable_passages(
  client: TestClient,
) -> None:
  upload_programs(client)
  debate_id = create_documentary(client)

  messages = run_debate(client, debate_id)

  completed = [
    m['payload']['intervention']
    for m in messages
    if m['type'] == 'intervention.completed'
  ]
  assert completed
  for payload in completed:
    assert payload['evidence_status'] == 'supported'
    assert payload['invalid_citation_markers'] == []
    assert payload['citations']
  detail = client.get(f'/api/debates/{debate_id}').json()
  assert detail['debate']['config']['grounding_mode'] == 'documentary'
  stored = detail['interventions']
  assert [i['citations'] for i in stored] == [p['citations'] for p in completed]
  filenames = set()
  for intervention in stored:
    assert intervention['evidence_status'] == 'supported'
    for citation in intervention['citations']:
      filenames.add(citation['filename'])
      chunk = client.get(
        f'/api/documents/{citation["document_id"]}/chunks/'
        f'{citation["chunk_id"]}'
      )
      assert chunk.status_code == 200
      assert chunk.json()['filename'] == citation['filename']
  # Speakers cite every party's program, not only their own.
  assert filenames == set(PROGRAMS)


def test_documentary_mode_requires_indexed_documents(
  client: TestClient,
) -> None:
  response = client.post(
    '/api/debates',
    json={
      'question': '¿Transporte?',
      'party_ids': PARTY_IDS[:2],
      'config': {'grounding_mode': 'documentary'},
    },
  )

  assert response.status_code == 422
  [error] = response.json()['detail']
  assert error['loc'] == ['body', 'config', 'grounding_mode']
  assert error['msg'] == 'No hay documentos indexados para el modo documental.'


def test_simulation_debate_has_no_evidence_fields(client: TestClient) -> None:
  upload_programs(client)
  debate_id = create_debate(client, party_ids=PARTY_IDS[:2])

  run_debate(client, debate_id)

  for intervention in client.get(f'/api/debates/{debate_id}').json()[
    'interventions'
  ]:
    assert intervention['citations'] == []
    assert intervention['evidence_status'] is None
    assert intervention['invalid_citation_markers'] == []


def test_citations_survive_a_restart(settings: Settings) -> None:
  with TestClient(create_app(settings)) as first:
    upload_programs(first)
    debate_id = create_documentary(first)
    run_debate(first, debate_id)
    before = first.get(f'/api/debates/{debate_id}').json()['interventions']

  with TestClient(create_app(settings)) as second:
    after = second.get(f'/api/debates/{debate_id}').json()['interventions']
    citation = after[0]['citations'][0]
    chunk = second.get(
      f'/api/documents/{citation["document_id"]}/chunks/{citation["chunk_id"]}'
    )

  assert after == before
  assert all(i['citations'] for i in after)
  assert chunk.status_code == 200


def test_multi_round_documentary_debate_end_to_end(
  client: TestClient,
) -> None:
  upload_programs(client)
  debate_id = create_debate(
    client,
    party_ids=PARTY_IDS[:3],
    grounding_mode='documentary',
    rounds=2,
    max_words_per_intervention=60,
  )

  messages = run_debate(client, debate_id)

  completed = [
    m['payload']['intervention']
    for m in messages
    if m['type'] == 'intervention.completed'
  ]
  assert {p['round_number'] for p in completed} == {1, 2}
  assert len({p['speaker_id'] for p in completed}) >= 2
  assert all(
    p['evidence_status'] in ('supported', 'unsupported', 'no_evidence')
    for p in completed
  )
  detail = client.get(f'/api/debates/{debate_id}').json()
  assert detail['debate']['status'] == 'stopped'
  assert [r['status'] for r in detail['rounds']] == [
    'completed',
    'completed',
    'cancelled',
  ]
  stored = detail['interventions']
  assert [i['id'] for i in stored] == [p['id'] for p in completed]
  for intervention in stored:
    assert intervention['evidence_status'] is not None
    for citation in intervention['citations']:
      # TXT and Markdown carry no page metadata; the citation says so.
      assert citation['page'] is None
      chunk = client.get(
        f'/api/documents/{citation["document_id"]}/chunks/'
        f'{citation["chunk_id"]}'
      )
      assert chunk.status_code == 200
      assert ' '.join(citation['excerpt'].split()) in ' '.join(
        chunk.json()['text'].split()
      )
