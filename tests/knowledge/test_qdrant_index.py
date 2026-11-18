from collections.abc import Iterator
from pathlib import Path

import pytest
from qdrant_client import QdrantClient

from agora.knowledge.embeddings import HashingEmbedder
from agora.knowledge.models import (
  Chunk,
  Document,
  DocumentFormat,
  DocumentStatus,
  RetrievalFilters,
  SourceType,
  chunk_id_for,
  content_hash,
)
from agora.knowledge.ports import VectorIndex
from agora.knowledge.qdrant_index import (
  QdrantVectorIndex,
  collection_name_for,
  open_qdrant_client,
)
from agora.shared.types import utc_now

EMBEDDER = HashingEmbedder(dimension=64)


@pytest.fixture
def client(tmp_path: Path) -> Iterator[QdrantClient]:
  qdrant = open_qdrant_client(tmp_path / 'qdrant')
  try:
    yield qdrant
  finally:
    qdrant.close()


def _document(
  doc_id: str,
  party_id: str | None = 'pfn',
  source_type: SourceType = 'party_program',
) -> Document:
  now = utc_now()
  return Document(
    id=doc_id,
    filename=f'{doc_id}.txt',
    party_id=party_id,
    source_type=source_type,
    format=DocumentFormat.TXT,
    content_hash=content_hash(doc_id.encode()),
    status=DocumentStatus.INDEXED,
    ingested_at=now,
    updated_at=now,
  )


def _chunks(doc_id: str, *texts: str) -> list[Chunk]:
  return [
    Chunk(
      chunk_id=chunk_id_for(doc_id, i),
      document_id=doc_id,
      index=i,
      text=text,
      page=i + 1,
      section='Vivienda' if i == 0 else None,
    )
    for i, text in enumerate(texts)
  ]


def _add(index: VectorIndex, document: Document, *texts: str) -> None:
  chunks = _chunks(document.id, *texts)
  index.upsert(
    document, chunks, EMBEDDER.embed_passages([c.text for c in chunks])
  )


def _index(client: QdrantClient) -> QdrantVectorIndex:
  return QdrantVectorIndex(client, EMBEDDER.space_id, EMBEDDER.dimension)


def _search(
  index: VectorIndex, query: str, filters: RetrievalFilters | None = None
) -> list[str]:
  hits = index.search(EMBEDDER.embed_query(query), limit=5, filters=filters)
  return [hit.chunk.chunk_id for hit in hits]


def test_search_returns_best_match_with_metadata(client: QdrantClient) -> None:
  index = _index(client)
  _add(
    index,
    _document('doc-a'),
    'Vivienda pública en alquiler asequible.',
    'Reducción de la jornada laboral.',
  )

  hits = index.search(EMBEDDER.embed_query('vivienda alquiler'), limit=1)

  assert len(hits) == 1
  assert hits[0].chunk.chunk_id == 'doc-a:0000'
  assert hits[0].chunk.text == 'Vivienda pública en alquiler asequible.'
  assert hits[0].chunk.page == 1
  assert hits[0].chunk.section == 'Vivienda'
  assert hits[0].filename == 'doc-a.txt'
  assert hits[0].party_id == 'pfn'
  assert hits[0].source_type == 'party_program'
  assert 0 < hits[0].score <= 1.0001


def test_filters_by_party_document_and_source(client: QdrantClient) -> None:
  index = _index(client)
  _add(index, _document('doc-a', 'pfn'), 'vivienda pública')
  _add(index, _document('doc-b', 'ufs'), 'vivienda privada')
  _add(index, _document('doc-c', None, 'reference'), 'vivienda informe')

  assert _search(index, 'vivienda', RetrievalFilters(party_ids=('ufs',))) == [
    'doc-b:0000'
  ]
  by_document = _search(
    index, 'vivienda', RetrievalFilters(document_ids=('doc-a', 'doc-c'))
  )
  assert set(by_document) == {'doc-a:0000', 'doc-c:0000'}
  assert (
    _search(
      index,
      'vivienda',
      RetrievalFilters(party_ids=('pfn', 'ufs'), source_types=('reference',)),
    )
    == []
  )
  assert _search(
    index, 'vivienda', RetrievalFilters(source_types=('reference',))
  ) == ['doc-c:0000']
  assert len(_search(index, 'vivienda')) == 3
  assert _search(index, 'vivienda', RetrievalFilters(party_ids=())) == []


def test_reupsert_is_idempotent_and_delete_removes_one_document(
  client: QdrantClient,
) -> None:
  index = _index(client)
  _add(index, _document('doc-a'), 'uno', 'dos')
  _add(index, _document('doc-a'), 'uno', 'dos')
  _add(index, _document('doc-b'), 'tres')

  assert index.count() == 3
  assert index.count('doc-a') == 2

  index.delete_document('doc-a')

  assert index.count('doc-a') == 0
  assert index.count() == 1


def test_upsert_rejects_mismatched_vectors(client: QdrantClient) -> None:
  index = _index(client)

  with pytest.raises(ValueError):
    index.upsert(_document('doc-a'), _chunks('doc-a', 'uno'), [])
  with pytest.raises(ValueError):
    index.upsert(_document('doc-a'), _chunks('doc-a', 'uno'), [[1.0, 0.0]])


def test_index_persists_after_reopening_the_client(tmp_path: Path) -> None:
  first = open_qdrant_client(tmp_path / 'qdrant')
  _add(_index(first), _document('doc-a'), 'vivienda pública')
  first.close()

  second = open_qdrant_client(tmp_path / 'qdrant')
  try:
    index = _index(second)
    assert index.count() == 1
    assert _search(index, 'vivienda') == ['doc-a:0000']
  finally:
    second.close()


def test_spaces_use_separate_collections(client: QdrantClient) -> None:
  other_embedder = HashingEmbedder(dimension=32)
  first = _index(client)
  second = QdrantVectorIndex(
    client, other_embedder.space_id, other_embedder.dimension
  )
  _add(first, _document('doc-a'), 'vivienda')

  assert collection_name_for(first.space_id) == 'agora_chunks__hashing-64'
  assert collection_name_for(second.space_id) == 'agora_chunks__hashing-32'
  assert second.count() == 0
  assert second.search(other_embedder.embed_query('vivienda'), limit=5) == []


def test_existing_collection_with_other_dimension_is_rejected(
  client: QdrantClient,
) -> None:
  _index(client)

  with pytest.raises(ValueError, match='dimension'):
    QdrantVectorIndex(client, EMBEDDER.space_id, 128)


def test_get_chunk_returns_stored_chunk_or_none(client: QdrantClient) -> None:
  index = _index(client)
  _add(index, _document('doc-a'), 'uno', 'dos')

  chunk = index.get_chunk('doc-a:0001')

  assert chunk is not None
  assert chunk.document_id == 'doc-a'
  assert chunk.text == 'dos'
  assert chunk.page == 2
  assert chunk.section is None
  assert index.get_chunk('doc-a:0009') is None
