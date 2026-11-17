import math
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from agora.config import Settings
from agora.knowledge.embeddings import (
  HashingEmbedder,
  SentenceTransformerEmbedder,
  build_embedder,
  embedding_space_id,
)
from agora.knowledge.ports import Embedder


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
  return sum(x * y for x, y in zip(a, b, strict=True))


def test_space_id_is_a_slug_of_model_and_dimension() -> None:
  assert (
    embedding_space_id('intfloat/multilingual-e5-small', 384)
    == 'intfloat-multilingual-e5-small-384'
  )
  assert embedding_space_id('Foo Bar/Baz_1', 8) == 'foo-bar-baz-1-8'


def test_space_ids_differ_by_model_and_dimension() -> None:
  ids = {
    embedding_space_id('a/model', 384),
    embedding_space_id('a/model', 256),
    embedding_space_id('b/model', 384),
  }

  assert len(ids) == 3


def test_hashing_embedder_is_deterministic_and_normalized() -> None:
  embedder: Embedder = HashingEmbedder(dimension=64)

  first = embedder.embed_passages(['Vivienda pública en alquiler'])[0]
  second = HashingEmbedder(dimension=64).embed_query(
    'Vivienda pública en alquiler'
  )

  assert first == second
  assert len(first) == 64
  assert math.isclose(math.sqrt(sum(x * x for x in first)), 1.0)
  assert embedder.space_id == 'hashing-64'
  assert embedder.dimension == 64


def test_hashing_embedder_folds_case_and_accents() -> None:
  embedder = HashingEmbedder()

  assert embedder.embed_query('EDUCACIÓN Pública') == embedder.embed_query(
    'educacion publica'
  )


def test_hashing_embedder_gives_lexical_relevance() -> None:
  embedder = HashingEmbedder()
  query = embedder.embed_query('¿Qué proponen sobre la vivienda?')
  housing, jobs = embedder.embed_passages(
    [
      'Construiremos vivienda pública en alquiler asequible.',
      'Reducción de la jornada laboral a 35 horas.',
    ]
  )

  assert _cosine(query, housing) > 0.3
  assert _cosine(query, jobs) < 0.1


def test_hashing_embedder_returns_zero_vector_for_text_without_tokens() -> None:
  assert set(HashingEmbedder(dimension=16).embed_query('¿?')) == {0.0}


class _StubModel:
  def __init__(self) -> None:
    self.calls: list[tuple[list[str], dict[str, Any]]] = []

  def encode(self, sentences: list[str], **kwargs: Any) -> list[list[float]]:
    self.calls.append((list(sentences), kwargs))
    return [[1.0, 0.0, 0.0] for _ in sentences]

  def get_sentence_embedding_dimension(self) -> int:
    return 3


def _stub_embedder(
  model_name: str, stub: _StubModel, loads: list[dict[str, Any]]
) -> SentenceTransformerEmbedder:
  def factory(name: str, **kwargs: Any) -> _StubModel:
    loads.append({'name': name, **kwargs})
    return stub

  return SentenceTransformerEmbedder(
    model_name,
    cache_folder=Path('/models'),
    local_files_only=True,
    batch_size=4,
    model_factory=factory,
  )


def test_sentence_transformer_applies_e5_prefixes() -> None:
  stub, loads = _StubModel(), list[dict[str, Any]]()
  embedder = _stub_embedder('intfloat/multilingual-e5-small', stub, loads)

  assert embedder.embed_passages(['uno', 'dos']) == [[1.0, 0.0, 0.0]] * 2
  embedder.embed_query('tres')

  assert stub.calls[0][0] == ['passage: uno', 'passage: dos']
  assert stub.calls[1][0] == ['query: tres']
  assert stub.calls[0][1]['normalize_embeddings'] is True
  assert stub.calls[0][1]['batch_size'] == 4


def test_sentence_transformer_without_e5_has_no_prefixes() -> None:
  stub, loads = _StubModel(), list[dict[str, Any]]()
  embedder = _stub_embedder('sentence-transformers/all-MiniLM', stub, loads)

  embedder.embed_passages(['uno'])
  embedder.embed_query('dos')

  assert [call[0] for call in stub.calls] == [['uno'], ['dos']]


def test_sentence_transformer_loads_lazily_once() -> None:
  stub, loads = _StubModel(), list[dict[str, Any]]()
  embedder = _stub_embedder('intfloat/multilingual-e5-small', stub, loads)

  assert loads == []
  assert embedder.space_id == 'intfloat-multilingual-e5-small-3'
  embedder.embed_query('x')

  assert loads == [
    {
      'name': 'intfloat/multilingual-e5-small',
      'device': 'cpu',
      'cache_folder': '/models',
      'local_files_only': True,
    }
  ]


def test_sentence_transformer_empty_batch_skips_the_model() -> None:
  stub, loads = _StubModel(), list[dict[str, Any]]()
  embedder = _stub_embedder('x-e5', stub, loads)

  assert embedder.embed_passages([]) == []
  assert loads == []


def test_build_embedder_returns_local_backends(tmp_path: Path) -> None:
  hashing = build_embedder(
    Settings(_env_file=None, data_dir=tmp_path, embedding_backend='hashing')
  )
  model = build_embedder(Settings(_env_file=None, data_dir=tmp_path))

  assert isinstance(hashing, HashingEmbedder)
  assert isinstance(model, SentenceTransformerEmbedder)
  assert model.model_name == 'intfloat/multilingual-e5-small'


@pytest.mark.skipif(
  os.environ.get('AGORA_RUN_MODEL_TESTS') != '1',
  reason='downloads/loads the real model; set AGORA_RUN_MODEL_TESTS=1',
)
def test_real_e5_model_ranks_relevant_passage_first() -> None:
  embedder = build_embedder(Settings(_env_file=None))
  housing, jobs = embedder.embed_passages(
    ['Construiremos vivienda pública en alquiler.', 'Subiremos el salario.']
  )
  query = embedder.embed_query('política de vivienda')

  assert embedder.dimension == 384
  assert _cosine(query, housing) > _cosine(query, jobs)
