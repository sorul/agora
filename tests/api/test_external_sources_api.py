"""External sources of a debate: listing and the explicit promotion of
one source to the local corpus (hashing embedder, Qdrant local mode and
SQLite under `tmp_path`; no network, Agora never downloads the page)."""

import json
from typing import Any

from fastapi.testclient import TestClient

from tests.api.helpers import PARTY_IDS, create_debate
from tests.api.test_debate_history import sql
from tests.api.test_documents_rest import _search

EXCERPT = (
  'La tasa de paro juvenil fue del 26,5 % en el tercer trimestre según '
  'la Encuesta de Población Activa.'
)
SOURCE = (
  'ext-paro',
  'https://www.ine.es/epa/paro-juvenil',
  'Encuesta de Población Activa',
  'INE',
  '2026-10-24',
  None,
  '2026-11-20T10:30:00+00:00',
  EXCERPT,
  'official_statistics',
  'fake',
  'hash-1',
)
UNDATED = (
  'ext-opinion',
  'https://blog.example.org/opinion',
  None,
  'blog.example.org',
  None,
  None,
  '2026-11-20T10:31:00+00:00',
  'Una columna sobre el empleo.',
  'opinion',
  'fake',
  'hash-1',
)


def _debate_with_sources(client: TestClient) -> str:
  debate_id = create_debate(client)
  for row in (SOURCE, UNDATED):
    sql(
      client,
      'INSERT INTO external_sources (debate_id, source_id, url, title,'
      ' publisher, published_date, last_updated, retrieved_at, excerpt,'
      ' source_kind, provider, query_hash)'
      ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
      (debate_id, *row),
    )
  return debate_id


def _promote(
  client: TestClient, debate_id: str, source_id: str, **body: Any
) -> Any:
  return client.post(
    f'/api/debates/{debate_id}/external-sources/{source_id}/promote',
    json=body,
  )


def _document_text(client: TestClient, document: dict[str, Any]) -> str:
  """Every indexed chunk of `document`, through the chunk endpoint."""
  texts = []
  for index in range(document['chunk_count']):
    chunk_id = f'{document["id"]}:{index:04d}'
    response = client.get(f'/api/documents/{document["id"]}/chunks/{chunk_id}')
    assert response.status_code == 200, response.text
    texts.append(response.json()['text'])
  return '\n'.join(texts)


def _stored_source(client: TestClient, debate_id: str) -> list[Any]:
  return [
    tuple(r)
    for r in sql(
      client,
      'SELECT * FROM external_sources WHERE debate_id = ? ORDER BY source_id',
      (debate_id,),
    )
  ]


def test_listing_shows_sources_and_nothing_is_promoted_without_the_call(
  client: TestClient,
) -> None:
  debate_id = _debate_with_sources(client)
  before = len(client.get('/api/documents').json())

  response = client.get(f'/api/debates/{debate_id}/external-sources')

  assert response.status_code == 200
  listed = {s['source_id']: s for s in response.json()}
  assert set(listed) == {'ext-paro', 'ext-opinion'}
  paro = listed['ext-paro']
  assert paro['url'] == SOURCE[1]
  assert paro['title'] == 'Encuesta de Población Activa'
  assert paro['publisher'] == 'INE'
  assert paro['published_date'] == '2026-10-24'
  assert paro['source_kind'] == 'official_statistics'
  assert paro['promoted'] is False
  assert paro['document_id'] is None
  assert listed['ext-opinion']['published_date'] is None
  assert len(client.get('/api/documents').json()) == before
  assert not any(
    d['origin'] == 'web' for d in client.get('/api/documents').json()
  )


def test_listing_unknown_debate_is_404(client: TestClient) -> None:
  response = client.get('/api/debates/nope/external-sources')
  assert response.status_code == 404


def test_promote_requires_explicit_confirmation(client: TestClient) -> None:
  debate_id = _debate_with_sources(client)
  before = client.get('/api/documents').json()

  missing = _promote(client, debate_id, 'ext-paro')
  refused = _promote(client, debate_id, 'ext-paro', confirm=False)

  for response in (missing, refused):
    assert response.status_code == 400
    assert 'confirma' in response.json()['detail'].casefold()
  assert client.get('/api/documents').json() == before


def test_promote_unknown_debate_or_source_is_404(client: TestClient) -> None:
  debate_id = _debate_with_sources(client)

  unknown_source = _promote(client, debate_id, 'ext-nada', confirm=True)
  unknown_debate = _promote(client, 'nope', 'ext-paro', confirm=True)

  assert unknown_source.status_code == 404
  assert unknown_debate.status_code == 404
  assert 'fuente' in unknown_source.json()['detail'].casefold()


def test_promote_indexes_the_excerpt_with_metadata_and_web_origin(
  client: TestClient,
) -> None:
  debate_id = _debate_with_sources(client)
  stored = _stored_source(client, debate_id)

  response = _promote(client, debate_id, 'ext-paro', confirm=True)

  assert response.status_code == 201, response.text
  body = response.json()
  assert body['action'] == 'created'
  document = body['document']
  assert document['status'] == 'indexed'
  assert document['chunk_count'] >= 1
  assert document['origin'] == 'web'
  assert document['origin_url'] == SOURCE[1]
  assert document['source_title'] == 'Encuesta de Población Activa'
  assert document['publication_date'] == '2026-10-24'
  assert document['party_id'] is None
  assert document['source_type'] == 'reference'
  assert document['format'] == 'markdown'
  listed = {d['id']: d for d in client.get('/api/documents').json()}
  assert listed[document['id']]['origin'] == 'web'
  # Indexed through the normal pipeline: the excerpt is retrievable.
  result = _search(client, 'tasa de paro juvenil EPA')
  assert any(p.chunk.document_id == document['id'] for p in result.passages)
  text = _document_text(client, document)
  assert '26,5 %' in text
  assert 'no descargó la página' in text
  assert 'INE' in text and SOURCE[1] in text
  assert '2026-11-20' in text
  # The external source row is left exactly as it was.
  assert _stored_source(client, debate_id) == stored


def test_undated_source_never_gets_an_invented_date(
  client: TestClient,
) -> None:
  debate_id = _debate_with_sources(client)

  response = _promote(client, debate_id, 'ext-opinion', confirm=True)

  assert response.status_code == 201, response.text
  document = response.json()['document']
  assert document['publication_date'] is None
  assert document['source_title'] is None
  text = _document_text(client, document)
  assert 'Fecha de publicación: no disponible' in text


def test_promoting_twice_answers_409(client: TestClient) -> None:
  debate_id = _debate_with_sources(client)
  first = _promote(client, debate_id, 'ext-paro', confirm=True)
  assert first.status_code == 201

  again = _promote(client, debate_id, 'ext-paro', confirm=True)
  other_party = _promote(
    client, debate_id, 'ext-paro', confirm=True, party_id=PARTY_IDS[0]
  )

  for response in (again, other_party):
    assert response.status_code == 409
    detail = response.json()['detail']
    assert detail['type'] == 'already_promoted'
    assert detail['document_id'] == first.json()['document']['id']
  web = [d for d in client.get('/api/documents').json() if d['origin'] == 'web']
  assert len(web) == 1


def test_listing_shows_the_promoted_state(client: TestClient) -> None:
  debate_id = _debate_with_sources(client)
  promoted = _promote(client, debate_id, 'ext-paro', confirm=True).json()

  listed = {
    s['source_id']: s
    for s in client.get(f'/api/debates/{debate_id}/external-sources').json()
  }

  assert listed['ext-paro']['promoted'] is True
  assert listed['ext-paro']['document_id'] == promoted['document']['id']
  assert listed['ext-opinion']['promoted'] is False


def test_deleting_the_document_makes_the_source_promotable_again(
  client: TestClient,
) -> None:
  debate_id = _debate_with_sources(client)
  first = _promote(client, debate_id, 'ext-paro', confirm=True).json()
  deleted = client.delete(f'/api/documents/{first["document"]["id"]}')
  assert deleted.status_code == 204

  listed = client.get(f'/api/debates/{debate_id}/external-sources').json()
  again = _promote(client, debate_id, 'ext-paro', confirm=True)

  assert not any(s['promoted'] for s in listed)
  assert again.status_code == 201


def test_party_assignment_is_optional_and_validated(
  client: TestClient,
) -> None:
  debate_id = _debate_with_sources(client)
  before = client.get('/api/documents').json()

  unknown = _promote(
    client, debate_id, 'ext-paro', confirm=True, party_id='nadie'
  )
  assert unknown.status_code == 422
  assert client.get('/api/documents').json() == before

  assigned = _promote(
    client, debate_id, 'ext-paro', confirm=True, party_id=PARTY_IDS[0]
  )
  assert assigned.status_code == 201, assigned.text
  document = assigned.json()['document']
  assert document['party_id'] == PARTY_IDS[0]
  assert document['source_type'] == 'reference'
  assert document['origin'] == 'web'


def _searched(
  client: TestClient, debate_id: str, agent_id: str, source_ids: list[str]
) -> None:
  sql(
    client,
    'INSERT INTO external_searches (debate_id, query, query_hash, scope,'
    ' agent_id, provider, status, result_count, source_ids, created_at)'
    " VALUES (?, 'q', 'h', 's', ?, 'fake', 'completed', ?, ?,"
    " '2026-11-20T10:30:00+00:00')",
    (debate_id, agent_id, len(source_ids), json.dumps(source_ids)),
  )


def _cited(
  client: TestClient, debate_id: str, speaker_id: str, source_id: str
) -> None:
  intervention_id = f'i-{speaker_id}'
  sql(
    client,
    'INSERT INTO interventions (id, debate_id, round_number, sequence,'
    ' speaker_id, kind, content, addressed_to, citations, created_at)'
    " VALUES (?, ?, 1, ?, ?, 'reply', 'Según [W1].', '[]', '[]',"
    " '2026-11-20T10:32:00+00:00')",
    (intervention_id, debate_id, PARTY_IDS.index(speaker_id) + 1, speaker_id),
  )
  sql(
    client,
    'INSERT INTO intervention_external_citations (intervention_id,'
    " position, marker, debate_id, source_id) VALUES (?, 0, 'W1', ?, ?)",
    (intervention_id, debate_id, source_id),
  )


def test_listing_says_who_searched_and_who_cited_each_source(
  client: TestClient,
) -> None:
  debate_id = _debate_with_sources(client)
  party_a, party_b = PARTY_IDS[0], PARTY_IDS[1]
  _searched(client, debate_id, party_a, ['ext-paro'])
  _searched(client, debate_id, party_b, ['ext-paro', 'ext-opinion'])
  _searched(client, debate_id, 'fact_checker', ['ext-paro'])
  # A repeated search by the same agent is listed once.
  _searched(client, debate_id, party_a, ['ext-paro'])
  _cited(client, debate_id, party_b, 'ext-opinion')

  listed = {
    s['source_id']: s
    for s in client.get(f'/api/debates/{debate_id}/external-sources').json()
  }

  assert listed['ext-paro']['retrieved_by'] == [
    party_a,
    party_b,
    'fact_checker',
  ]
  assert listed['ext-paro']['cited_by'] == []
  assert listed['ext-opinion']['retrieved_by'] == [party_b]
  assert listed['ext-opinion']['cited_by'] == [party_b]


def test_a_source_without_a_search_record_has_no_attribution(
  client: TestClient,
) -> None:
  debate_id = _debate_with_sources(client)

  listed = client.get(f'/api/debates/{debate_id}/external-sources').json()

  assert all(s['retrieved_by'] == [] for s in listed)
  assert all(s['cited_by'] == [] for s in listed)
