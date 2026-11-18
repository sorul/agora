"""Document dates and versions over REST: upload, metadata edits without
re-embedding, source versions and validation (hashing embedder, Qdrant
local mode, FakeLLM; no network)."""

import json
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api import app as app_module
from agora.api.app import create_app
from agora.config import Settings
from agora.knowledge.runtime import KnowledgeRuntime
from agora.llm.fake import FakeLLM
from agora.llm.fake_fact_check import FactCheckResponder
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest, LLMResponse
from tests.api.helpers import PARTY_IDS
from tests.api.test_documentary_debates import (
  create_documentary,
  run_debate,
  upload_programs,
)

PARTY = PARTY_IDS[0]
TEXT = 'Vivienda pública en alquiler asequible para jóvenes.'


def _upload(
  client: TestClient, name: str, text: str = TEXT, **form: str
) -> Any:
  return client.post(
    '/api/documents', files={'file': (name, text.encode())}, data=form
  )


def _patch(client: TestClient, document_id: str, **body: Any) -> Any:
  return client.patch(f'/api/documents/{document_id}/metadata', json=body)


def _runtime(client: TestClient) -> KnowledgeRuntime:
  runtime = client.app.state.knowledge  # type: ignore[attr-defined]
  assert isinstance(runtime, KnowledgeRuntime)
  return runtime


def _forbid_index_writes(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  stack = _runtime(client)._stack
  assert stack is not None

  def refuse(*args: object, **kwargs: object) -> None:
    raise AssertionError('metadata edits must not touch the vector index')

  monkeypatch.setattr(stack.index, 'upsert', refuse)
  monkeypatch.setattr(stack.index, 'delete_document', refuse)


def test_upload_with_publication_date_and_version(client: TestClient) -> None:
  response = _upload(
    client,
    'programa.txt',
    party_id=PARTY,
    publication_date='2023-05-10',
    effective_date=' 2023-06-01 ',
    document_version='  v2 ',
    source_title='Programa  electoral',
  )

  assert response.status_code == 201, response.text
  document = response.json()['document']
  assert document['publication_date'] == '2023-05-10'
  assert document['effective_date'] == '2023-06-01'
  assert document['document_version'] == 'v2'
  assert document['source_title'] == 'Programa electoral'
  assert document['source_key'] == 'programa electoral'
  assert document['metadata_updated_at'] is not None
  assert document['versions'] == []
  assert document['version_ambiguity'] is False


def test_unknown_metadata_stays_null(client: TestClient) -> None:
  response = _upload(client, 'sin_fecha.txt')

  document = response.json()['document']
  for field in (
    'publication_date',
    'effective_date',
    'document_version',
    'source_title',
    'metadata_updated_at',
    'source_key',
  ):
    assert document[field] is None, field


@pytest.mark.parametrize(
  ('field', 'value'),
  [
    ('publication_date', '2023-02-30'),
    ('publication_date', '10/05/2023'),
    ('effective_date', '2023-13-01'),
    ('publication_date', '2023-05-10T00:00:00'),
    ('document_version', 'v' * 61),
    ('source_title', 't' * 201),
  ],
)
def test_invalid_metadata_is_rejected_before_storing(
  client: TestClient, field: str, value: str
) -> None:
  response = _upload(client, 'malo.txt', **{field: value})

  assert response.status_code == 422
  [error] = response.json()['detail']
  assert error['loc'] == ['body', field]
  assert error['msg'][0].isupper()  # Spanish message, not pydantic's
  assert client.get('/api/documents').json() == []


def test_patch_rejects_invalid_dates_in_spanish(client: TestClient) -> None:
  document_id = _upload(client, 'a.txt').json()['document']['id']

  response = _patch(client, document_id, publication_date='2024-02-30')

  assert response.status_code == 422
  [error] = response.json()['detail']
  assert error['loc'] == ['body', 'publication_date']
  assert 'AAAA-MM-DD' in error['msg']


def test_patch_rejects_unknown_documents_and_fields(
  client: TestClient,
) -> None:
  document_id = _upload(client, 'a.txt').json()['document']['id']

  missing = _patch(client, 'doc-0000000000000000', document_version='v1')
  extra = _patch(client, document_id, filename='otro.txt')

  assert missing.status_code == 404
  assert missing.json()['detail'] == 'Documento no encontrado.'
  assert extra.status_code == 422


def test_metadata_edit_keeps_ids_chunks_and_never_reembeds(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  created = _upload(client, 'a.txt', party_id=PARTY).json()['document']
  chunk_id = f'{created["id"]}:0000'
  _forbid_index_writes(client, monkeypatch)

  response = _patch(
    client,
    created['id'],
    publication_date='2022-01-15',
    document_version='2022',
    source_title='Programa',
  )
  cleared = _patch(client, created['id'], document_version=None)

  assert response.status_code == 200, response.text
  edited = response.json()
  assert edited['id'] == created['id']
  assert edited['filename'] == 'a.txt'
  assert edited['party_id'] == PARTY
  assert edited['chunk_count'] == created['chunk_count']
  assert edited['updated_at'] == created['updated_at']
  assert edited['publication_date'] == '2022-01-15'
  assert edited['metadata_updated_at'] is not None
  # Only the fields sent change; an explicit null clears one.
  assert cleared.json()['document_version'] is None
  assert cleared.json()['publication_date'] == '2022-01-15'
  chunk = client.get(f'/api/documents/{created["id"]}/chunks/{chunk_id}')
  assert chunk.status_code == 200
  assert chunk.json()['text'] == TEXT


def test_metadata_edit_does_not_build_the_knowledge_stack(
  client: TestClient,
) -> None:
  # Stored before this app instance: the runtime is still lazy.
  created = _upload(client, 'a.txt').json()['document']
  runtime = _runtime(client)
  client.portal.call(runtime.close)  # type: ignore[union-attr]

  response = _patch(client, created['id'], publication_date='2020-01-01')

  assert response.status_code == 200
  assert response.json()['publication_date'] == '2020-01-01'


def test_unchanged_reupload_and_reindex_keep_metadata(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  created = _upload(
    client, 'a.txt', publication_date='2021-03-01', source_title='Plan'
  ).json()['document']

  same = _upload(client, 'a.txt')
  reindexed = client.post(
    f'/api/documents/{created["id"]}/reindex', params={'force': True}
  )
  changed = _upload(client, 'a.txt', text=TEXT + ' Segunda versión.')
  _forbid_index_writes(client, monkeypatch)
  tagged = _upload(
    client,
    'a.txt',
    text=TEXT + ' Segunda versión.',
    **{
      'document_version': 'v3',
    },
  )

  assert same.json()['action'] == 'unchanged'
  for body in (same.json(), reindexed.json(), changed.json()):
    assert body['document']['publication_date'] == '2021-03-01'
    assert body['document']['source_title'] == 'Plan'
  assert changed.json()['action'] == 'updated'
  # Metadata on an unchanged upload is a metadata edit (no re-embedding).
  assert tagged.status_code == 200
  assert tagged.json()['action'] == 'unchanged'
  assert tagged.json()['document']['document_version'] == 'v3'
  assert tagged.json()['document']['publication_date'] == '2021-03-01'


def test_versions_of_one_source_are_ordered_by_publication_date(
  client: TestClient,
) -> None:
  # Uploaded newest first: upload order must not decide the order.
  ids = {}
  for name, published, version in (
    ('p2023.txt', '2023-04-01', '2023'),
    ('p2019.txt', '2019-04-01', '2019'),
    ('p_sin_fecha.txt', None, 'borrador'),
  ):
    form = {'party_id': PARTY, 'source_title': ' Programa Electoral '}
    form['document_version'] = version
    if published is not None:
      form['publication_date'] = published
    text = f'{TEXT} Edición {version}.'
    ids[name] = _upload(client, name, text, **form).json()['document']['id']
  _upload(
    client, 'otro.txt', 'Texto distinto.', source_title='programa electoral'
  )  # same title, no party: another source

  listed = {d['filename']: d for d in client.get('/api/documents').json()}

  newest = listed['p2023.txt']
  assert newest['source_key'] == 'programa electoral'
  assert [v['document_id'] for v in newest['versions']] == [
    ids['p2019.txt'],
    ids['p_sin_fecha.txt'],
  ]
  assert newest['versions'][0] == {
    'document_id': ids['p2019.txt'],
    'filename': 'p2019.txt',
    'publication_date': '2019-04-01',
    'document_version': '2019',
  }
  # An undated version makes the chronology ambiguous.
  assert newest['version_ambiguity'] is True
  assert listed['otro.txt']['versions'] == []
  assert listed['otro.txt']['version_ambiguity'] is False

  _patch(client, ids['p_sin_fecha.txt'], source_title=None)
  listed = {d['filename']: d for d in client.get('/api/documents').json()}
  assert [v['document_id'] for v in listed['p2023.txt']['versions']] == [
    ids['p2019.txt']
  ]
  assert listed['p2023.txt']['version_ambiguity'] is False

  _patch(client, ids['p2019.txt'], publication_date='2023-04-01')
  listed = {d['filename']: d for d in client.get('/api/documents').json()}
  # Same date, different versions: ambiguous too.
  assert listed['p2023.txt']['version_ambiguity'] is True


def test_historical_citations_survive_metadata_edits(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  upload_programs(client)
  debate_id = create_documentary(client)
  run_debate(client, debate_id)
  before = client.get(f'/api/debates/{debate_id}').json()
  citations = [
    c for i in before['interventions'] for c in i.get('citations', [])
  ]
  assert citations
  _forbid_index_writes(client, monkeypatch)

  for document_id in {c['document_id'] for c in citations}:
    response = _patch(
      client,
      document_id,
      publication_date='2018-01-01',
      document_version='antiguo',
      source_title='Programa',
    )
    assert response.status_code == 200

  after = client.get(f'/api/debates/{debate_id}').json()
  assert after['interventions'] == before['interventions']
  assert after['verifications'] == before['verifications']
  for citation in citations:
    chunk = client.get(
      f'/api/documents/{citation["document_id"]}/chunks/{citation["chunk_id"]}'
    )
    assert chunk.status_code == 200


METRO = 'Ampliaremos el metro y bajaremos el precio del abono de transporte.'


class SupportingVerifier(FakeLLM):
  """Debate turns as usual; extracted claims are restated as the program
  text (so passages are retrieved) and every verified claim is
  `supported` by its first passage."""

  def __init__(self) -> None:
    super().__init__(responder=SpanishDebateResponder())

  async def complete(self, request: LLMRequest) -> LLMResponse:
    purpose = request.metadata.get('purpose')
    if purpose == 'claim_extraction':
      self.requests.append(request)
      claims = json.loads(FactCheckResponder()(request))['claims']
      restated = [
        {**c, 'kind': 'factual', 'target_party_id': None, 'text': METRO}
        for c in claims
      ]
      content = json.dumps({'claims': restated}, ensure_ascii=False)
      return LLMResponse(
        content=content, model=request.model or 'fake', usage=None
      )
    if purpose != 'fact_check':
      return await super().complete(request)
    self.requests.append(request)
    refs = re.findall(r'<afirmacion ref="(A\d+)"', request.messages[1].content)
    content = json.dumps(
      {
        'verdicts': [
          {
            'claim_ref': ref,
            'status': 'supported',
            'explanation': 'Un fragmento lo recoge.',
            'uncertainty': 'low',
            'evidence': [{'marker': 'E1', 'relation': 'supports'}],
          }
          for ref in refs
        ]
      }
    )
    return LLMResponse(
      content=content, model=request.model or 'fake', usage=None
    )


def test_findings_expose_flags_and_evidence_snapshots(
  settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
  llm = SupportingVerifier()
  monkeypatch.setattr(app_module, 'build_inner_llm', lambda settings: llm)
  with TestClient(create_app(settings)) as client:
    _check_flags_and_snapshots(client)


def _check_flags_and_snapshots(client: TestClient) -> None:
  upload_programs(client)
  dated = {d['filename']: d['id'] for d in client.get('/api/documents').json()}
  _patch(
    client,
    dated['programa_a.txt'],
    publication_date='2023-05-10',
    document_version='v2',
    source_title='Programa',
  )
  # An older version of the same source, about something else.
  _upload(
    client,
    'programa_a_2019.txt',
    'Sanidad y educación pública.',
    party_id=PARTY_IDS[0],
    source_title='programa',
  )
  debate_id = create_documentary(client)
  messages = run_debate(client, debate_id)
  live = [m['payload'] for m in messages if m['type'] == 'round.verified']

  before = client.get(f'/api/debates/{debate_id}').json()['verifications']
  findings = [f for v in before for f in v['findings']]
  evidence = [e for f in findings for e in f['evidence']]
  for document_id in dated.values():
    _patch(client, document_id, publication_date='2000-01-01')
  after = client.get(f'/api/debates/{debate_id}').json()['verifications']

  assert before == live
  supported = [f for f in findings if f['status'] == 'supported']
  assert supported
  for finding in supported:
    assert finding['flags'] == ['multiple_versions']
    assert finding['uncertainty'] == 'medium'  # raised from the reply's low
  snapshots = {
    (e['document_id'], e['publication_date'], e['document_version'])
    for e in evidence
  }
  assert (dated['programa_a.txt'], '2023-05-10', 'v2') in snapshots
  # Later edits never rewrite what a verdict relied on.
  assert after == before
