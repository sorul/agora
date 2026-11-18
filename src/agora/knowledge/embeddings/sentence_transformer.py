"""Local sentence-transformers embedder (CPU inference)."""

import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from agora.knowledge.embeddings.space import embedding_space_id


class EncoderModel(Protocol):
  """The subset of `SentenceTransformer` this adapter uses."""

  def encode(self, sentences: list[str], **kwargs: Any) -> Any: ...

  def get_sentence_embedding_dimension(self) -> int | None: ...


ModelFactory = Callable[..., EncoderModel]


def _load_sentence_transformer(name: str, **kwargs: Any) -> EncoderModel:
  # Imported lazily: torch is heavy and unused by the hashing backend.
  from sentence_transformers import SentenceTransformer

  # Its overloaded `encode` is wider than `EncoderModel` states.
  model: Any = SentenceTransformer(name, **kwargs)
  return model  # type: ignore[no-any-return]


class SentenceTransformerEmbedder:
  """Embeds with a local sentence-transformers model, loaded on first use.

  E5 models are trained with `query: ` / `passage: ` prefixes; they are
  added automatically when the model name contains `e5`. Vectors are
  L2-normalized so cosine and dot product agree.
  """

  def __init__(
    self,
    model_name: str,
    *,
    cache_folder: Path,
    local_files_only: bool = False,
    device: str = 'cpu',
    batch_size: int = 32,
    model_factory: ModelFactory | None = None,
  ) -> None:
    self.model_name = model_name
    self._cache_folder = cache_folder
    self._local_files_only = local_files_only
    self._device = device
    self._batch_size = batch_size
    self._factory = model_factory or _load_sentence_transformer
    self._is_e5 = 'e5' in model_name.casefold()
    self._model: EncoderModel | None = None
    self._dimension: int | None = None
    self._lock = threading.Lock()

  @property
  def space_id(self) -> str:
    return embedding_space_id(self.model_name, self.dimension)

  @property
  def dimension(self) -> int:
    self._load()
    assert self._dimension is not None
    return self._dimension

  def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
    prefix = 'passage: ' if self._is_e5 else ''
    return self._encode([prefix + text for text in texts])

  def embed_query(self, text: str) -> list[float]:
    prefix = 'query: ' if self._is_e5 else ''
    return self._encode([prefix + text])[0]

  def _encode(self, texts: list[str]) -> list[list[float]]:
    if not texts:
      return []
    model = self._load()
    vectors = model.encode(
      texts,
      batch_size=self._batch_size,
      normalize_embeddings=True,
      convert_to_numpy=True,
      show_progress_bar=False,
    )
    result: list[list[float]] = np.asarray(vectors, dtype=float).tolist()
    return result

  def _load(self) -> EncoderModel:
    with self._lock:
      if self._model is None:
        model = self._factory(
          self.model_name,
          device=self._device,
          cache_folder=str(self._cache_folder),
          local_files_only=self._local_files_only,
        )
        dimension = model.get_sentence_embedding_dimension()
        if not dimension:
          raise ValueError(f'{self.model_name} has no fixed dimension')
        self._dimension = dimension
        self._model = model
      return self._model
