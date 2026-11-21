"""Qdrant local-mode implementation of the `VectorIndex` port.

Local mode stores the collections on disk under one directory, which a
single process may open at a time; the owner must `close()` the client.
Each embedding space has its own collection, so vectors of different
models or dimensions are never mixed.
"""

import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient, models

from agora.knowledge.models import (
  Chunk,
  Document,
  RetrievalFilters,
  RetrievedPassage,
)

COLLECTION_PREFIX = 'agora_chunks__'
# Fixed forever: point ids must stay stable across restarts and versions.
POINT_NAMESPACE = uuid.UUID('6f2c1d3e-8a4b-4c5d-9e7f-0a1b2c3d4e5f')


def open_qdrant_client(path: Path) -> QdrantClient:
  """A persistent local-mode client; no server or network involved."""
  path.mkdir(parents=True, exist_ok=True)
  return QdrantClient(path=str(path))


def collection_name_for(space_id: str) -> str:
  return COLLECTION_PREFIX + space_id


def point_id_for(space_id: str, chunk_id: str) -> str:
  """Deterministic, so re-upserting a chunk overwrites its point."""
  return str(uuid.uuid5(POINT_NAMESPACE, space_id + chunk_id))


class QdrantVectorIndex:
  """Chunks of one embedding space in one cosine-distance collection.

  Payload indexes are not created: local mode ignores them (filters still
  work by scanning, which is fine for a personal corpus).
  """

  def __init__(
    self, client: QdrantClient, space_id: str, dimension: int
  ) -> None:
    self._client = client
    self._space_id = space_id
    self._dimension = dimension
    self._collection = collection_name_for(space_id)
    # Writes so far (see `VersionedIndex`): invalidates retrieval caches.
    self._version = 0
    self._ensure_collection()

  @property
  def space_id(self) -> str:
    return self._space_id

  @property
  def version(self) -> int:
    return self._version

  def upsert(
    self,
    document: Document,
    chunks: Sequence[Chunk],
    vectors: Sequence[Sequence[float]],
  ) -> None:
    if len(chunks) != len(vectors):
      raise ValueError('every chunk needs exactly one vector')
    if any(len(vector) != self._dimension for vector in vectors):
      raise ValueError(f'vectors must have dimension {self._dimension}')
    if not chunks:
      return
    points = [
      models.PointStruct(
        id=point_id_for(self._space_id, chunk.chunk_id),
        vector=list(vector),
        payload=_payload(document, chunk),
      )
      for chunk, vector in zip(chunks, vectors, strict=True)
    ]
    self._version += 1
    self._client.upsert(self._collection, points=points, wait=True)

  def delete_document(self, document_id: str) -> None:
    self._version += 1
    self._client.delete(
      self._collection,
      points_selector=models.FilterSelector(
        filter=_match('document_id', [document_id])
      ),
      wait=True,
    )

  def search(
    self,
    vector: Sequence[float],
    *,
    limit: int,
    filters: RetrievalFilters | None = None,
  ) -> list[RetrievedPassage]:
    if limit < 1 or _matches_nothing(filters):
      return []
    response = self._client.query_points(
      self._collection,
      query=list(vector),
      limit=limit,
      query_filter=_to_filter(filters),
      with_payload=True,
    )
    return [
      _to_passage(point.payload or {}, point.score) for point in response.points
    ]

  def get_chunk(self, chunk_id: str) -> Chunk | None:
    points = self._client.retrieve(
      self._collection,
      ids=[point_id_for(self._space_id, chunk_id)],
      with_payload=True,
    )
    if not points:
      return None
    return _to_chunk(points[0].payload or {})

  def count(self, document_id: str | None = None) -> int:
    count_filter = (
      None if document_id is None else _match('document_id', [document_id])
    )
    result = self._client.count(
      self._collection, count_filter=count_filter, exact=True
    )
    return result.count

  def _ensure_collection(self) -> None:
    if not self._client.collection_exists(self._collection):
      self._client.create_collection(
        self._collection,
        vectors_config=models.VectorParams(
          size=self._dimension, distance=models.Distance.COSINE
        ),
      )
      return
    params = self._client.get_collection(self._collection).config.params
    size = getattr(params.vectors, 'size', None)
    if size != self._dimension:
      raise ValueError(
        f'collection {self._collection} has dimension {size}, '
        f'expected {self._dimension}'
      )


def _payload(document: Document, chunk: Chunk) -> dict[str, Any]:
  return {
    'document_id': document.id,
    'chunk_id': chunk.chunk_id,
    'index': chunk.index,
    'text': chunk.text,
    'page': chunk.page,
    'section': chunk.section,
    'filename': document.filename,
    'party_id': document.party_id,
    'source_type': document.source_type,
  }


def _match(key: str, values: Sequence[str]) -> models.Filter:
  return models.Filter(
    must=[
      models.FieldCondition(key=key, match=models.MatchAny(any=list(values)))
    ]
  )


def _restrictions(
  filters: RetrievalFilters | None,
) -> list[tuple[str, Sequence[str]]]:
  if filters is None:
    return []
  return [
    (key, values)
    for key, values in (
      ('party_id', filters.party_ids),
      ('document_id', filters.document_ids),
      ('source_type', filters.source_types),
    )
    if values is not None
  ]


def _matches_nothing(filters: RetrievalFilters | None) -> bool:
  """An empty allow-list (e.g. `party_ids=()`) can match no point."""
  return any(not values for _, values in _restrictions(filters))


def _to_filter(filters: RetrievalFilters | None) -> models.Filter | None:
  conditions: list[models.Condition] = []
  for key, values in _restrictions(filters):
    conditions.append(
      models.FieldCondition(key=key, match=models.MatchAny(any=list(values)))
    )
  return models.Filter(must=conditions) if conditions else None


def _to_chunk(payload: dict[str, Any]) -> Chunk:
  return Chunk(
    chunk_id=payload['chunk_id'],
    document_id=payload['document_id'],
    index=payload['index'],
    text=payload['text'],
    page=payload.get('page'),
    section=payload.get('section'),
  )


def _to_passage(payload: dict[str, Any], score: float) -> RetrievedPassage:
  return RetrievedPassage(
    chunk=_to_chunk(payload),
    score=score,
    filename=payload['filename'],
    party_id=payload.get('party_id'),
    source_type=payload['source_type'],
  )
