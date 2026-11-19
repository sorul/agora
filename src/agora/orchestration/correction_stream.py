"""Withholding correction metadata from a streamed intervention.

Spokespersons declare which of their own contradicted claims a turn
corrects with a structured protocol over plain text (the LLM port
streams text only; no provider-specific structured output is used):
the visible text comes first, then optionally ONE trailing metadata
block introduced by `METADATA_SENTINEL` and followed by compact JSON,

    ⟦METADATOS⟧{"correcciones":[{"ref":"V-ab12cd","tipo":"rectifica"}]}

(`tipo` `rectifica` → `corrected`, `reconoce` → `acknowledged`; see
`orchestration.corrections.parse_metadata` for the schema and its
validation). The sentinel uses the mathematical white square brackets
U+27E6/U+27E7, which natural Spanish text does not contain, and matches
case-insensitively anywhere (on its own line or right after the text).

`MetadataSplitter` cuts the stream at the sentinel: everything from it
on is collected as the raw block (`metadata`) and never streamed nor
persisted. While the text since a `⟦` can still become the sentinel it
is buffered (at most `len(METADATA_SENTINEL)` characters) and released
as plain text as soon as it cannot. A block longer than
`METADATA_MAX_CHARS` is dropped (`overflow`).

Legacy inline markers, `[RECTIFICO V-xxxxxx]` / `[RECONOZCO V-xxxxxx]`
(exactly `MARKER`), are still removed from the visible text so they are
never shown, but they no longer resolve anything (`legacy_markers` only
records them for logging). `MarkerFilter` does that conservatively:

- it only removes a *well-formed* marker (one `MARKER.fullmatch`es),
  plus one whitespace character right after it, so `texto [M] más`
  becomes `texto más` (no double space); anything that merely looks
  similar (`[F1]`, `[RECTIFICO V-ab12]`, `[CORRIJO V-…]`, an unclosed
  bracket) passes through unchanged, character for character;
- it only buffers while the text since a `[` can still become a marker,
  and never more than `MARKER_MAX_CHARS` characters; a longer run is
  released as plain text;
- what is still buffered when the visible text ends (the stream ends or
  the metadata block starts) is released as plain text. A cancelled
  turn is discarded as a whole, so its buffers are simply dropped.

`CorrectionStream` composes splitter → marker filter → `WordLimiter`,
so the word limit counts visible words only and the published tokens
equal the persisted `content`. When the turn may correct something
(`collect_after_limit`), hitting the word limit does not end the
stream: the rest of the visible text is discarded while the stream is
still read for a trailing block (bounded by the request's `max_tokens`;
`done` tells the caller when reading on is pointless).
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from agora.orchestration.word_limit import WordLimiter
from agora.verification.models import ClaimResolution

METADATA_SENTINEL = '\u27e6METADATOS\u27e7'
METADATA_MAX_CHARS = 2048
METADATA_MAX_ENTRIES = 10
METADATA_KINDS = {
  'rectifica': ClaimResolution.CORRECTED,
  'reconoce': ClaimResolution.ACKNOWLEDGED,
}
# Output tokens reserved for the block on top of the visible limit, so a
# turn that uses its whole word budget can still close its block.
METADATA_BASE_TOKENS = 24
METADATA_TOKENS_PER_ENTRY = 20
_SENTINEL_OPEN = METADATA_SENTINEL[0]
_SENTINEL_CLOSE = METADATA_SENTINEL[-1]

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
  """A requested correction: the claim reference and its kind."""

  ref: str
  resolution: ClaimResolution


def metadata_token_allowance(entries: int) -> int:
  """Extra output tokens for a block of up to `entries` entries (none
  without entries)."""
  if entries <= 0:
    return 0
  bounded = min(entries, METADATA_MAX_ENTRIES)
  return METADATA_BASE_TOKENS + METADATA_TOKENS_PER_ENTRY * bounded


def format_metadata(markers: Sequence[CorrectionMarker]) -> str:
  """The trailing block (sentinel included) declaring `markers`."""
  kinds = {v: k for k, v in METADATA_KINDS.items()}
  entries = [{'ref': m.ref, 'tipo': kinds[m.resolution]} for m in markers]
  data = json.dumps(
    {'correcciones': entries}, ensure_ascii=False, separators=(',', ':')
  )
  return f'{METADATA_SENTINEL}{data}'


def neutralize_metadata(text: str) -> str:
  """Untrusted `text` that can never contain the sentinel (its brackets
  become parentheses; the length is kept)."""
  return text.replace(_SENTINEL_OPEN, '(').replace(_SENTINEL_CLOSE, ')')


class MetadataSplitter:
  """Incremental cut at the sentinel; see the module docstring."""

  def __init__(self) -> None:
    self._pending = ''
    self._block: list[str] | None = None
    self._size = 0
    self.overflow = False

  @property
  def started(self) -> bool:
    """Whether the sentinel was seen (the visible text has ended)."""
    return self._block is not None

  @property
  def metadata(self) -> str | None:
    """The raw block after the sentinel, `None` without a sentinel or
    when the block overflowed."""
    if self._block is None or self.overflow:
      return None
    return ''.join(self._block)

  def feed(self, delta: str) -> str:
    """The visible part of `delta`."""
    out: list[str] = []
    for index, char in enumerate(delta):
      if self._block is not None:
        self._collect(delta[index:])
        break
      self._push(char, out)
    return ''.join(out)

  def flush(self) -> str:
    """Release a buffered partial sentinel as plain text."""
    pending, self._pending = self._pending, ''
    return pending

  def _push(self, char: str, out: list[str]) -> None:
    if not self._pending:
      if char == _SENTINEL_OPEN:
        self._pending = char
      else:
        out.append(char)
      return
    candidate = self._pending + char
    folded = candidate.upper()
    if folded == METADATA_SENTINEL:
      self._pending = ''
      self._block = []
      return
    if METADATA_SENTINEL.startswith(folded):
      self._pending = candidate
      return
    # Not the sentinel: release its first character and rescan the rest
    # (it may start a real sentinel; it is too short to complete one).
    self._pending = ''
    out.append(candidate[0])
    for later in candidate[1:]:
      self._push(later, out)

  def _collect(self, text: str) -> None:
    if self.overflow or self._block is None:
      return
    self._size += len(text)
    if self._size > METADATA_MAX_CHARS:
      self.overflow = True
      self._block.clear()
      return
    self._block.append(text)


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
  """`MetadataSplitter` → `MarkerFilter` → `WordLimiter`: `feed`
  returns the visible text to publish, `metadata` the raw trailing
  block and `legacy_markers` the (non-resolving) inline markers that
  were removed."""

  def __init__(self, max_words: int, *, collect_after_limit: bool = False):
    self._splitter = MetadataSplitter()
    self._filter = MarkerFilter()
    self._limiter = WordLimiter(max_words)
    self._collect_after_limit = collect_after_limit
    self._visible_ended = False
    self.legacy_markers: list[CorrectionMarker] = []

  @property
  def text(self) -> str:
    """Everything emitted so far (the content to persist)."""
    return self._limiter.text

  @property
  def truncated(self) -> bool:
    """Whether the visible text hit the word limit."""
    return self._limiter.truncated

  @property
  def done(self) -> bool:
    """Whether reading the rest of the stream is pointless: the word
    limit was hit and no block is expected after it, or the block
    overflowed."""
    if self._splitter.overflow:
      return True
    return self._limiter.truncated and not self._collect_after_limit

  @property
  def metadata(self) -> str | None:
    """The raw block after the sentinel (`None` without one). Only
    meaningful once the stream was read to its end."""
    return self._splitter.metadata

  def feed(self, delta: str) -> str:
    visible = self._splitter.feed(delta)
    out = self._apply(self._filter.feed(visible)) if visible else ''
    if self._splitter.started:
      out += self._end_visible()
    return out

  def finish(self) -> str:
    """Flush the buffers at the end of the stream."""
    if self._visible_ended:
      return ''
    out = self._apply(self._filter.feed(self._splitter.flush()))
    return out + self._end_visible()

  def _end_visible(self) -> str:
    if self._visible_ended:
      return ''
    self._visible_ended = True
    return self._apply(self._filter.flush())

  def _apply(self, segments: list[Segment]) -> str:
    out: list[str] = []
    for segment in segments:
      if self._limiter.truncated:
        break
      if isinstance(segment, str):
        out.append(self._limiter.feed(segment))
      else:
        self.legacy_markers.append(segment)
    return ''.join(out)
