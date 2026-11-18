from itertools import pairwise

import pytest

from agora.knowledge.chunking import chunk_segments
from agora.knowledge.models import ExtractedSegment


def words(count: int, prefix: str = 'palabra') -> str:
  return ' '.join(f'{prefix}{i}' for i in range(count))


def test_short_segments_become_one_chunk_each() -> None:
  segments = (
    ExtractedSegment(text='Uno', page=1),
    ExtractedSegment(text='Dos', page=2, section='Empleo'),
  )

  chunks = chunk_segments('doc-1', segments)

  assert [(c.chunk_id, c.index, c.text, c.page, c.section) for c in chunks] == [
    ('doc-1:0000', 0, 'Uno', 1, None),
    ('doc-1:0001', 1, 'Dos', 2, 'Empleo'),
  ]
  assert all(c.document_id == 'doc-1' for c in chunks)


def test_long_segment_splits_on_whitespace_with_overlap() -> None:
  text = words(400)
  segment = ExtractedSegment(text=text, page=4, section='Vivienda')

  chunks = chunk_segments('doc-1', (segment,), size=1000, overlap=150)

  assert len(chunks) > 1
  for chunk in chunks:
    assert 0 < len(chunk.text) <= 1000
    assert chunk.text in text
    assert chunk.text == chunk.text.strip()
    assert chunk.page == 4
    assert chunk.section == 'Vivienda'
    # Boundaries never split a word.
    for token in chunk.text.split():
      assert token in text.split()
  for previous, current in pairwise(chunks):
    head = current.text.split()[0]
    assert head in previous.text[-200:]
  assert chunks[-1].text.endswith('palabra399')
  assert chunks[0].text.startswith('palabra0 ')


def test_prefers_paragraph_breaks() -> None:
  first = words(180, 'a')
  second = words(180, 'b')
  segment = ExtractedSegment(text=f'{first}\n\n{second}')

  chunks = chunk_segments('doc-1', (segment,), size=1000, overlap=150)

  assert chunks[0].text == first


def test_never_crosses_segments() -> None:
  segments = (
    ExtractedSegment(text=words(300, 'p1x'), page=1),
    ExtractedSegment(text=words(300, 'p2x'), page=2),
  )

  chunks = chunk_segments('doc-1', segments)

  for chunk in chunks:
    prefix = f'p{chunk.page}x'
    assert all(token.startswith(prefix) for token in chunk.text.split())
  assert [c.index for c in chunks] == list(range(len(chunks)))


def test_hard_cuts_tokens_longer_than_the_chunk() -> None:
  segment = ExtractedSegment(text='x' * 2500)

  chunks = chunk_segments('doc-1', (segment,), size=1000, overlap=150)

  assert all(0 < len(c.text) <= 1000 for c in chunks)
  assert chunks[0].text == 'x' * 1000


def test_is_deterministic() -> None:
  segments = (ExtractedSegment(text=words(500), page=1),)

  assert chunk_segments('doc-1', segments) == chunk_segments('doc-1', segments)


@pytest.mark.parametrize(('size', 'overlap'), [(0, 0), (100, 100), (10, -1)])
def test_rejects_invalid_parameters(size: int, overlap: int) -> None:
  with pytest.raises(ValueError):
    chunk_segments('doc-1', (), size=size, overlap=overlap)
