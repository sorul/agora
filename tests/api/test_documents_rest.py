"""REST document management over the real local stack (hashing embedder,
Qdrant local mode and SQLite under `tmp_path`)."""

import threading
import time
from collections.abc import Iterator, Sequence
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from agora.knowledge.embeddings import HashingEmbedder, build_embedder
from agora.knowledge.models import RetrievalResult
from agora.knowledge.ports import Embedder
from agora.knowledge.runtime import KnowledgeRuntime
from tests.api.helpers import PARTY_IDS
from tests.knowledge.fixtures import (
  CORRUPTED_PDF,
  SAMPLE_MARKDOWN,
  docx_bytes,
  pdf_bytes,
)

TXT = 'Vivienda pública en alquiler asequible para jóvenes.'.encode()


def _upload(
  client: TestClient,
  name: str,
  data: bytes,
  **form: str,
) -> Any:
  return client.post('/api/documents', files={'file': (name, data)}, data=form)


def _runtime(client: TestClient) -> KnowledgeRuntime:
  runtime = client.app.state.knowledge  # type: ignore[attr-defined]
  assert isinstance(runtime, KnowledgeRuntime)
  return runtime


def _search(client: TestClient, query: str) -> RetrievalResult:
  runtime = _runtime(client)

  async def run() -> RetrievalResult:
    return await (await runtime.retrieval()).retrieve(query)

  assert client.portal is not None
  return client.portal.call(run)


@pytest.fixture
def small_client(settings: Settings) -> Iterator[TestClient]:
  limited = settings.model_copy(update={'max_upload_bytes': 16})
  with TestClient(create_app(limited)) as test_client:
    yield test_client


def test_upload_each_format_and_list(client: TestClient) -> None:
  party = PARTY_IDS[0]
  uploads = [
    ('a.txt', TXT, {}),
    ('b.md', SAMPLE_MARKDOWN.encode(), {'party_id': party}),
    ('c.pdf', pdf_bytes(['Empleo y jornada.', 'Sanidad pública.']), {}),
    ('d.docx', docx_bytes([('h1', 'Educación'), ('p', 'Becas.')]), {}),
  ]
  for name, data, form in uploads:
    response = _upload(client, name, data, **form)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body['action'] == 'created'
    assert body['document']['status'] == 'indexed'
    assert body['document']['chunk_count'] >= 1

  listed = client.get('/api/documents').json()

  assert [d['filename'] for d in listed] == ['a.txt', 'b.md', 'c.pdf', 'd.docx']
  by_name = {d['filename']: d for d in listed}
  assert by_name['a.txt']['source_type'] == 'reference'
  assert by_name['a.txt']['party_id'] is None
  assert by_name['b.md']['source_type'] == 'party_program'
  assert by_name['b.md']['party_id'] == party
  assert by_name['b.md']['format'] == 'markdown'
  assert by_name['c.pdf']['page_count'] == 2
  assert by_name['a.txt']['embedding_space'] == 'hashing-256'
  assert all(d['stale'] is False for d in listed)


def test_reupload_unchanged_modified_and_duplicate(client: TestClient) -> None:
  first = _upload(client, 'a.txt', TXT).json()['document']

  same = _upload(client, 'a.txt', TXT)
  assert same.status_code == 200
  assert same.json()['action'] == 'unchanged'

  modified = _upload(client, 'a.txt', TXT + b' Y transporte.')
  assert modified.status_code == 201
  assert modified.json()['action'] == 'updated'
  assert modified.json()['document']['id'] == first['id']

  duplicate = _upload(client, 'copia.txt', TXT + b' Y transporte.')
  assert duplicate.status_code == 409
  detail = duplicate.json()['detail']
  assert detail['duplicate_of'] == first['id']
  assert detail['type'] == 'duplicate'
  assert len(client.get('/api/documents').json()) == 1


@pytest.mark.parametrize(
  ('name', 'data', 'code'),
  [
    ('vacio.txt', b'   \n ', 'empty'),
    ('roto.pdf', CORRUPTED_PDF, 'corrupted'),
    ('escaneado.pdf', pdf_bytes([None]), 'scanned'),
  ],
)
def test_failed_ingestion_is_persisted_and_listed(
  client: TestClient, name: str, data: bytes, code: str
) -> None:
  response = _upload(client, name, data)

  assert response.status_code == 200
  assert response.json()['action'] == 'failed'
  [listed] = client.get('/api/documents').json()
  assert listed['status'] == 'failed'
  assert listed['error_code'] == code
  assert listed['error_message']
  assert listed['chunk_count'] == 0


def test_rejected_uploads_store_nothing(client: TestClient) -> None:
  unsupported = _upload(client, 'hoja.xlsx', b'PK\x03\x04 data')
  assert unsupported.status_code == 415
  assert 'Formato no admitido' in unsupported.json()['detail']

  unknown = _upload(client, 'a.txt', TXT, party_id='no-existe')
  assert unknown.status_code == 422
  assert unknown.json()['detail'][0]['loc'] == ['body', 'party_id']

  bad_type = _upload(client, 'a.txt', TXT, source_type='web')
  assert bad_type.status_code == 422

  nameless = _upload(client, '..', TXT)
  assert nameless.status_code == 422

  assert client.get('/api/documents').json() == []


def test_too_large_upload_is_rejected(small_client: TestClient) -> None:
  response = _upload(small_client, 'a.txt', b'x' * 17)

  assert response.status_code == 413
  assert small_client.get('/api/documents').json() == []
  assert _upload(small_client, 'b.txt', b'x' * 16).status_code == 201


def test_filename_is_reduced_to_its_basename(
  client: TestClient, settings: Settings
) -> None:
  response = _upload(client, '../../etc/evil.txt', TXT)
  windows = _upload(client, '..\\..\\win.txt', TXT + b' otro')

  assert response.json()['document']['filename'] == 'evil.txt'
  assert windows.json()['document']['filename'] == 'win.txt'
  assert not (settings.data_dir.parent / 'etc').exists()
  copies = list(settings.documents_dir.rglob('*.txt'))
  assert len(copies) == 2
  assert all(settings.documents_dir in c.parents for c in copies)


def test_reindex_document(client: TestClient, settings: Settings) -> None:
  doc_id = _upload(client, 'a.txt', TXT).json()['document']['id']

  skipped = client.post(f'/api/documents/{doc_id}/reindex')
  forced = client.post(f'/api/documents/{doc_id}/reindex?force=true')

  assert skipped.status_code == 200
  assert skipped.json()['action'] == 'unchanged'
  assert forced.json()['action'] == 'updated'
  assert client.post('/api/documents/doc-x/reindex').status_code == 404

  for copy in (settings.documents_dir / doc_id).iterdir():
    copy.chmod(0o644)
    copy.unlink()
  missing = client.post(f'/api/documents/{doc_id}/reindex?force=true')
  assert missing.status_code == 410


def test_chunk_endpoint_shows_passage_with_page(client: TestClient) -> None:
  pdf = _upload(client, 'p.pdf', pdf_bytes(['Uno.', 'Sanidad pública.']))
  txt = _upload(client, 't.txt', TXT)
  pdf_id = pdf.json()['document']['id']
  txt_id = txt.json()['document']['id']

  second = client.get(f'/api/documents/{pdf_id}/chunks/{pdf_id}:0001')
  plain = client.get(f'/api/documents/{txt_id}/chunks/{txt_id}:0000')

  assert second.status_code == 200
  assert second.json()['page'] == 2
  assert 'Sanidad' in second.json()['text']
  assert second.json()['filename'] == 'p.pdf'
  assert plain.json()['page'] is None
  assert plain.json()['text'] == TXT.decode()
  # A chunk of another document is not served under this one.
  other = client.get(f'/api/documents/{txt_id}/chunks/{pdf_id}:0000')
  assert other.status_code == 404
  missing = client.get(f'/api/documents/{txt_id}/chunks/{txt_id}:0099')
  assert missing.status_code == 404


def test_delete_document(client: TestClient) -> None:
  doc_id = _upload(client, 'a.txt', TXT).json()['document']['id']

  assert client.delete(f'/api/documents/{doc_id}').status_code == 204

  assert client.get('/api/documents').json() == []
  chunk = client.get(f'/api/documents/{doc_id}/chunks/{doc_id}:0000')
  assert chunk.status_code == 404
  assert client.delete(f'/api/documents/{doc_id}').status_code == 404
  assert _search(client, 'vivienda').empty


def test_documents_persist_across_restart(settings: Settings) -> None:
  with TestClient(create_app(settings)) as first:
    doc_id = _upload(first, 'a.txt', TXT).json()['document']['id']

  with TestClient(create_app(settings)) as second:
    [listed] = second.get('/api/documents').json()
    chunk = second.get(f'/api/documents/{doc_id}/chunks/{doc_id}:0000')
    result = _search(second, 'vivienda alquiler')

  assert listed['id'] == doc_id
  assert listed['status'] == 'indexed'
  assert chunk.status_code == 200
  assert [p.chunk.document_id for p in result.passages] == [doc_id]


def test_runtime_is_lazy(client: TestClient) -> None:
  assert client.get('/api/documents').status_code == 200
  assert client.get('/api/documents/doc-x/chunks/doc-x:0000').status_code == 404

  assert _runtime(client).initialized is False
  _upload(client, 'a.txt', TXT)
  assert _runtime(client).initialized is True


def test_unavailable_model_answers_503_and_retries(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  def unavailable(_: Settings) -> Embedder:
    raise OSError('model not cached and downloads are disabled')

  monkeypatch.setattr('agora.knowledge.runtime.build_embedder', unavailable)

  response = _upload(client, 'a.txt', TXT)

  assert response.status_code == 503
  assert 'no está disponible' in response.json()['detail']
  assert _runtime(client).initialized is False
  monkeypatch.undo()
  assert _upload(client, 'a.txt', TXT).status_code == 201


class _BlockingEmbedder(HashingEmbedder):
  """A (local) hashing embedder whose passages block until released,
  once `armed`."""

  def __init__(self, dimension: int) -> None:
    super().__init__(dimension)
    self.armed = threading.Event()
    self.entered = threading.Event()
    self.release = threading.Event()

  def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
    if self.armed.is_set():
      self.entered.set()
      self.release.wait(timeout=10)
    return super().embed_passages(texts)


def test_debate_can_be_created_while_a_document_embeds(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  holder: list[_BlockingEmbedder] = []

  def blocking(settings: Settings) -> Embedder:
    embedder = _BlockingEmbedder(build_embedder(settings).dimension)
    holder.append(embedder)
    return embedder

  monkeypatch.setattr('agora.knowledge.runtime.build_embedder', blocking)
  # A debate needs an indexed document: index one before blocking.
  assert _upload(
    client, 'indexed.txt', b'Documento ya indexado.'
  ).status_code == (201)
  [embedder] = holder
  embedder.armed.set()
  uploads: list[int] = []
  upload = threading.Thread(
    target=lambda: uploads.append(_upload(client, 'a.txt', TXT).status_code)
  )
  upload.start()
  try:
    deadline = time.monotonic() + 10
    while not holder and time.monotonic() < deadline:
      time.sleep(0.01)
    assert holder and holder[0].entered.wait(timeout=10)
    created: list[int] = []
    create = threading.Thread(
      target=lambda: created.append(
        client.post(
          '/api/debates',
          json={
            'question': '¿Vivienda?',
            'party_ids': PARTY_IDS[:2],
            'config': {
              'pause_after_each_intervention': False,
            },
          },
        ).status_code
      )
    )
    create.start()
    create.join(timeout=5)
    assert created == [201]
  finally:
    for embedder in holder:
      embedder.release.set()
    upload.join(timeout=10)
  assert uploads == [201]
