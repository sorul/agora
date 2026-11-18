"""Removing correction markers from a streamed intervention.

Spokespersons resolve their own contradicted claims with an internal
marker, `[RECTIFICO V-xxxxxx]` or `[RECONOZCO V-xxxxxx]` (case-insensitive,
whitespace tolerated inside the brackets: exactly `MARKER`), written right
before a natural-language correction sentence. The audience never sees
the marker: `MarkerFilter` removes it from the model's deltas while they
stream, so the published tokens and the persisted `content` hold only
natural language and are identical.

The filter is deterministic and conservative:

- it only removes a *well-formed* marker (one `MARKER.fullmatch`es),
  plus one whitespace character right after it, so `texto [M] más`
  becomes `texto más` (no double space); anything that merely looks
  similar (`[F1]`, `[RECTIFICO V-ab12]`, `[CORRIJO V-…]`, an unclosed
  bracket) passes through unchanged, character for character;
- it only buffers while the text since a `[` can still become a marker,
  and never more than `MARKER_MAX_CHARS` characters; a longer run is
  released as plain text;
- what is still buffered when the stream ends is released by `flush`
  (an unterminated marker is plain text). A cancelled turn is discarded
  as a whole, so its buffer is simply dropped.

`CorrectionStream` composes the filter with the `WordLimiter`: markers
are removed *before* words are counted, so the word limit counts visible
words only, and each extracted marker records the offset in the visible
text where it stood (`PositionedMarker.offset`), which is where its
correction sentence starts. Markers after the word limit are dropped
with the rest of the stream.
"""

import re
from dataclasses import dataclass
from enum import Enum

from agora.orchestration.word_limit import WordLimiter
from agora.verification.models import ClaimResolution

CORRECT_MARKER = 'RECTIFICO'
ACKNOWLEDGE_MARKER = 'RECONOZCO'
MARKER = re.compile(
  r'\[\s*(RECTIFICO|RECONOZCO)\s+V\s*-\s*([0-9a-f]{6,64})\s*\]',
  re.IGNORECASE,
)
RESOLUTIONS = {
  CORRECT_MARKER: ClaimResolution.CORRECTED,
  ACKNOWLEDGE_MARKER: ClaimResolution.ACKNOWLEDGED,
}
# Longest marker the filter buffers: the minimal well-formed marker with
# 64 hex digits is 78 characters; the rest leaves room for extra spaces.
MARKER_MAX_CHARS = 96
_VERBS = (CORRECT_MARKER, ACKNOWLEDGE_MARKER)
_HEX = frozenset('0123456789abcdefABCDEF')
_MAX_DIGITS = 64
_MIN_DIGITS = 6


@dataclass(frozen=True)
class CorrectionMarker:
  ref: str
  resolution: ClaimResolution


@dataclass(frozen=True)
class PositionedMarker:
  """A marker extracted from the stream; `offset` is the length of the
  visible text emitted before it."""

  ref: str
  resolution: ClaimResolution
  offset: int


def marker_of(verb: str, digits: str) -> CorrectionMarker:
  return CorrectionMarker(f'V-{digits.lower()}', RESOLUTIONS[verb.upper()])


class _Scan(Enum):
  INVALID = 'invalid'
  PARTIAL = 'partial'
  COMPLETE = 'complete'


def _skip_space(text: str, i: int) -> int:
  while i < len(text) and text[i].isspace():
    i += 1
  return i


def _scan(text: str) -> _Scan:
  """Whether `text` (starting with `[`) is a marker, a prefix of one, or
  neither. Hand-written because `re` has no partial matching."""
  n = len(text)
  if n > MARKER_MAX_CHARS or not text.startswith('['):
    return _Scan.INVALID
  i = _skip_space(text, 1)
  j = i
  while j < n and text[j].isascii() and text[j].isalpha():
    j += 1
  word = text[i:j].upper()
  if j == n:
    if any(v.startswith(word) for v in _VERBS):
      return _Scan.PARTIAL
    return _Scan.INVALID
  if word not in _VERBS or not text[j].isspace():
    return _Scan.INVALID
  i = _skip_space(text, j)
  if i == n:
    return _Scan.PARTIAL
  if text[i] not in 'Vv':
    return _Scan.INVALID
  i = _skip_space(text, i + 1)
  if i == n:
    return _Scan.PARTIAL
  if text[i] != '-':
    return _Scan.INVALID
  i = _skip_space(text, i + 1)
  j = i
  while j < n and text[j] in _HEX:
    j += 1
  if j - i > _MAX_DIGITS:
    return _Scan.INVALID
  if j == n:
    return _Scan.PARTIAL
  if j - i < _MIN_DIGITS:
    return _Scan.INVALID
  i = _skip_space(text, j)
  if i == n:
    return _Scan.PARTIAL
  if text[i] != ']' or i != n - 1:
    return _Scan.INVALID
  return _Scan.COMPLETE


Segment = str | CorrectionMarker


class MarkerFilter:
  """Incremental marker remover; see the module docstring."""

  def __init__(self) -> None:
    self._pending = ''
    self._drop_space = False
    self._text: list[str] = []
    self._out: list[Segment] = []

  def feed(self, delta: str) -> list[Segment]:
    """Visible text and extracted markers of `delta`, in order."""
    for char in delta:
      self._push(char)
    return self._take()

  def flush(self) -> list[Segment]:
    """Release whatever is still buffered as plain text."""
    self._text.append(self._pending)
    self._pending = ''
    return self._take()

  def _push(self, char: str) -> None:
    if self._pending:
      candidate = self._pending + char
      scan = _scan(candidate)
      if scan is _Scan.PARTIAL:
        self._pending = candidate
        return
      match = MARKER.fullmatch(candidate)
      self._pending = ''
      if scan is _Scan.COMPLETE and match is not None:
        self._end_text()
        self._out.append(marker_of(match.group(1), match.group(2)))
        self._drop_space = True
        return
      # Not a marker: release its first character, rescan the rest
      # (it may hold the start of a real marker).
      self._text.append(candidate[0])
      for rest in candidate[1:]:
        self._push(rest)
      return
    if self._drop_space:
      self._drop_space = False
      if char.isspace():
        return
    if char == '[':
      self._pending = char
      return
    self._text.append(char)

  def _end_text(self) -> None:
    text = ''.join(self._text)
    self._text.clear()
    if text:
      self._out.append(text)

  def _take(self) -> list[Segment]:
    self._end_text()
    out, self._out = self._out, []
    return out


class CorrectionStream:
  """`MarkerFilter` then `WordLimiter`: `feed` returns the visible text
  to publish, `markers` the extracted markers with their offsets."""

  def __init__(self, max_words: int) -> None:
    self._filter = MarkerFilter()
    self._limiter = WordLimiter(max_words)
    self.markers: list[PositionedMarker] = []

  @property
  def text(self) -> str:
    """Everything emitted so far (the content to persist)."""
    return self._limiter.text

  @property
  def truncated(self) -> bool:
    return self._limiter.truncated

  def feed(self, delta: str) -> str:
    return self._apply(self._filter.feed(delta))

  def finish(self) -> str:
    """Flush the filter at the end of the stream."""
    return self._apply(self._filter.flush())

  def _apply(self, segments: list[Segment]) -> str:
    out: list[str] = []
    for segment in segments:
      if self._limiter.truncated:
        break
      if isinstance(segment, str):
        out.append(self._limiter.feed(segment))
      else:
        self.markers.append(
          PositionedMarker(
            segment.ref, segment.resolution, len(self._limiter.text)
          )
        )
    return ''.join(out)
