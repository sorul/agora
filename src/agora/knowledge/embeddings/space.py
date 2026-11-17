"""Embedding space identity: one model at one dimension."""

import re


def embedding_space_id(model_name: str, dimension: int) -> str:
  """Slug of the model plus its dimension, e.g.
  `intfloat-multilingual-e5-small-384`. Vectors of different spaces are
  never compared or stored together."""
  slug = re.sub(r'[^a-z0-9]+', '-', model_name.casefold()).strip('-')
  return f'{slug}-{dimension}'
