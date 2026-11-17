"""Deterministic dependency-free embedder for tests and offline dev."""

import hashlib
import math
import re
import unicodedata
from collections.abc import Sequence

from agora.knowledge.embeddings.space import embedding_space_id

HASHING_MODEL_NAME = 'hashing'

# Frequent Spanish function words; they carry no topic and would make
# unrelated texts look similar.
_STOPWORD_TEXT = (
  'a al algo ante como con contra cual cuando de del desde donde durante '
  'el ella en entre es esta este esto hay la las le les lo los mas me mi '
  'muy no nos o para pero por que quien se segun si sin sobre son su sus '
  'tambien te un una uno unos unas y ya'
)
_STOPWORDS = frozenset(_STOPWORD_TEXT.split())
_TOKEN = re.compile(r'[a-z0-9]+')


def _fold(text: str) -> str:
  decomposed = unicodedata.normalize('NFKD', text.casefold())
  return ''.join(c for c in decomposed if not unicodedata.combining(c))


def _tokens(text: str) -> list[str]:
  tokens = []
  for token in _TOKEN.findall(_fold(text)):
    if len(token) < 2 or token in _STOPWORDS:
      continue
    # Crude plural folding so `viviendas` matches `vivienda`.
    if len(token) > 4 and token.endswith('s'):
      token = token[:-1]
    tokens.append(token)
  return tokens


class HashingEmbedder:
  """Bag-of-words feature hashing, L2-normalized.

  Not semantic, but lexical overlap yields a meaningful cosine score, so
  retrieval behaviour can be tested without downloading a model.
  """

  def __init__(self, dimension: int = 256) -> None:
    if dimension < 1:
      raise ValueError('dimension must be positive')
    self._dimension = dimension
    self._space_id = embedding_space_id(HASHING_MODEL_NAME, dimension)

  @property
  def space_id(self) -> str:
    return self._space_id

  @property
  def dimension(self) -> int:
    return self._dimension

  def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
    return [self._embed(text) for text in texts]

  def embed_query(self, text: str) -> list[float]:
    return self._embed(text)

  def _embed(self, text: str) -> list[float]:
    vector = [0.0] * self._dimension
    for token in _tokens(text):
      digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
      vector[int.from_bytes(digest, 'big') % self._dimension] += 1.0
    norm = math.sqrt(sum(x * x for x in vector))
    return vector if norm == 0 else [x / norm for x in vector]
