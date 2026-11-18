"""Deterministic, segment-scoped text chunking."""

from collections.abc import Sequence

from agora.knowledge.models import Chunk, ExtractedSegment, chunk_id_for

DEFAULT_CHUNK_SIZE = 1000
DEFAULT_CHUNK_OVERLAP = 150


def chunk_segments(
  document_id: str,
  segments: Sequence[ExtractedSegment],
  *,
  size: int = DEFAULT_CHUNK_SIZE,
  overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> tuple[Chunk, ...]:
  """Split each segment into chunks of at most `size` characters.

  Chunks never span two segments, so page and section stay exact. Within
  a segment consecutive chunks share about `overlap` characters, cuts
  prefer paragraph breaks, then whitespace, and only split a word that is
  longer than `size` on its own. Indexes are global and contiguous.
  """
  if size <= 0 or not 0 <= overlap < size:
    raise ValueError('chunking needs size > 0 and 0 <= overlap < size')
  chunks: list[Chunk] = []
  for segment in segments:
    for text in _split(segment.text, size, overlap):
      index = len(chunks)
      chunks.append(
        Chunk(
          chunk_id=chunk_id_for(document_id, index),
          document_id=document_id,
          index=index,
          text=text,
          page=segment.page,
          section=segment.section,
        )
      )
  return tuple(chunks)


def _split(text: str, size: int, overlap: int) -> list[str]:
  pieces: list[str] = []
  start = _skip_space(text, 0)
  while start < len(text):
    end = _cut(text, start, size)
    piece = text[start:end].strip()
    if piece:
      pieces.append(piece)
    if end >= len(text):
      break
    start = _skip_space(
      text, max(_overlap_start(text, end, overlap), start + 1)
    )
  return pieces


def _cut(text: str, start: int, size: int) -> int:
  """End of the chunk starting at `start`, at a natural boundary."""
  limit = start + size
  if limit >= len(text):
    return len(text)
  floor = start + size // 2
  for boundary in ('\n\n', '\n'):
    position = text.rfind(boundary, floor, limit)
    if position != -1:
      return position
  position = text.rfind(' ', floor, limit + 1)
  return limit if position == -1 else position


def _overlap_start(text: str, end: int, overlap: int) -> int:
  """Start of the next chunk: `overlap` characters back from `end`, moved
  forward to the beginning of a word (or to `end` if none fits)."""
  start = max(end - overlap, 0)
  while 0 < start < end and not text[start - 1].isspace():
    start += 1
  return start


def _skip_space(text: str, position: int) -> int:
  while position < len(text) and text[position].isspace():
    position += 1
  return position
