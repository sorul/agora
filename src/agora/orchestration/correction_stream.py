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

Models do not always copy the sentinel exactly, so `MetadataSplitter`
recognizes a bounded family of variants. Each character is compared
after NFKC normalization and upper-casing (fullwidth letters and
brackets, `metadatos`, a no-break space all fold), and a candidate is

    [fence] opener pad METADATOS pad closer [follow]

- opener one of `⟦ [ 【 « <` or `<<`; closer one of `⟧ ] 】 » >` or
  `>>` (any opener with any closer); pad at most 2 spaces or tabs;
- the exact canonical form `⟦METADATOS⟧` (after folding) counts on its
  own; every other variant counts only when `follow` comes right after
  it: at most 4 whitespace characters, then `{` or a code fence
  (three backticks). So `[METADATOS de la ley]`, `Los [METADATOS] del
  estudio` or `[F1]` are ordinary text and pass through unchanged,
  character for character;
- `fence`, an opening code fence right before the sentinel (three
  backticks, an optional ASCII alphanumeric tag of at most 10
  characters such as `json`, at most 4 whitespace characters), is
  dropped together with it, so no dangling fence is left visible; a
  fence after the sentinel and the closing fence after the JSON are
  part of the block (`parse_metadata` accepts them).

Everything from the sentinel on (from `{` or the fence after a variant)
is collected as the raw block (`metadata`) and never streamed nor
persisted. While the text since an opener or a backtick can still
become a sentinel it is buffered (at most `SENTINEL_MAX_CHARS`
characters) and released as plain text as soon as it cannot. A block
longer than `METADATA_MAX_CHARS` is dropped (`overflow`).
`neutralize_metadata` defuses the same family in untrusted prompt text.

Claim references must never reach the transcript either: `RefFilter`
removes every bare reference, `V-` (or `v-`) plus 6 to 64 hex digits
not preceded nor followed by a letter, digit, `_` or `-`, and its
bracketed forms `[V-…]` / `(V-…)` (at most 2 spaces inside). Words
such as `V-dalle`, `V-8`, `V-ab12cd-2` or `XV-ab12cd` pass through. The
whitespace around a removed reference is normalized minimally: of the
whitespace before and after it only one character is kept, and the one
before is dropped when closing punctuation follows (`según V-ab12cd,`
becomes `según,`). The filter buffers at most one whitespace character
plus a candidate of at most `REF_MAX_CHARS` characters.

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

`CorrectionStream` composes splitter → marker filter → reference
filter → `WordLimiter`, so the word limit counts visible words only
(removed references are not words) and the published tokens
equal the persisted `content`. When the turn may correct something
(`collect_after_limit`), hitting the word limit does not end the
stream: the rest of the visible text is discarded while the stream is
still read for a trailing block (bounded by the request's `max_tokens`;
`done` tells the caller when reading on is pointless).
"""

import json
import re
import unicodedata
from collections.abc import Callable, Sequence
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
_SENTINEL_WORD = 'METADATOS'
_OPENERS = '⟦[【«<'
_CLOSERS = '⟧]】»>'
_FENCE = '```'
_FENCE_TAG_MAX = 10
_PAD_MAX = 2
_GAP_MAX = 4
# Longest candidate: fence (3 + 10 + 4) and variant (2 + 2 + 9 + 2 + 2 +
# 4 + 3 = 24).
SENTINEL_MAX_CHARS = 48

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
_BARE_REF = re.compile(r'[Vv]-[0-9a-fA-F]{6,64}')
_REF_CLOSERS = {'[': ']', '(': ')'}
_OPENING_PUNCT = frozenset('([{«¿¡')
_CLOSING_PUNCT = frozenset('.,;:!?)]}»…')
# Longest bracketed reference: `[`, 2 spaces, `V-`, 64 digits, 2 spaces,
# `]`, plus the terminator a bare reference needs.
REF_MAX_CHARS = 73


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


class _Scan(Enum):
  INVALID = 'invalid'
  PARTIAL = 'partial'
  COMPLETE = 'complete'


def _fold(char: str) -> str:
  """`char` as the sentinel scan compares it (NFKC, upper case); `\\0`
  when it folds to several characters, so the scan stays one to one."""
  folded = unicodedata.normalize('NFKC', char).upper()
  return folded if len(folded) == 1 else '\0'


def _skip(text: str, i: int, pred: Callable[[str], bool]) -> int:
  while i < len(text) and pred(text[i]):
    i += 1
  return i


def _is_pad(char: str) -> bool:
  return char in ' \t'


def _is_tag(char: str) -> bool:
  return char.isascii() and char.isalnum()


def _scan_sentinel(folded: str) -> tuple[_Scan, int]:
  """Whether the folded candidate `folded` (starting with an opener or a
  backtick) is a sentinel variant, a prefix of one, or neither; for a
  complete one, also where its block starts. See the module docstring.
  Hand-written because `re` has no partial matching."""
  n = len(folded)
  invalid, partial = (_Scan.INVALID, 0), (_Scan.PARTIAL, 0)
  if n > SENTINEL_MAX_CHARS:
    return invalid
  i = 0
  if folded[0] == '`':
    i = _skip(folded, 0, '`'.__eq__)
    if i > len(_FENCE):
      return invalid
    if i == n:
      return partial
    if i < len(_FENCE):
      return invalid
    for pred, limit in ((_is_tag, _FENCE_TAG_MAX), (str.isspace, _GAP_MAX)):
      j = _skip(folded, i, pred)
      if j - i > limit:
        return invalid
      if j == n:
        return partial
      i = j
  start = i
  if folded[i] not in _OPENERS:
    return invalid
  i += 1
  if folded[start] == '<' and i < n and folded[i] == '<':
    i += 1
  j = _skip(folded, i, _is_pad)
  if j - i > _PAD_MAX:
    return invalid
  i = j
  for expected in _SENTINEL_WORD:
    if i == n:
      return partial
    if folded[i] != expected:
      return invalid
    i += 1
  j = _skip(folded, i, _is_pad)
  if j - i > _PAD_MAX:
    return invalid
  i = j
  if i == n:
    return partial
  if folded[i] not in _CLOSERS:
    return invalid
  i += 1
  if folded[start:i] == METADATA_SENTINEL:
    return _Scan.COMPLETE, i
  if i == n:
    return partial
  if folded[i - 1] == '>' and folded[i] == '>':
    i += 1
  j = _skip(folded, i, str.isspace)
  if j - i > _GAP_MAX:
    return invalid
  if j == n:
    return partial
  i = j
  if folded[i] == '{':
    return (_Scan.COMPLETE, i) if i == n - 1 else invalid
  if folded[i] == '`':
    ticks = _skip(folded, i, '`'.__eq__) - i
    if ticks == len(_FENCE) and i + ticks == n:
      return _Scan.COMPLETE, i
    if i + ticks == n and ticks < len(_FENCE):
      return partial
  return invalid


def neutralize_metadata(text: str) -> str:
  """Untrusted `text` that can never contain the sentinel nor one of its
  variants: the canonical brackets everywhere, and the brackets of every
  variant (also one cut short by the end of `text`) become parentheses;
  the length is kept."""
  folded = ''.join(_fold(c) for c in text)
  chars = list(text)
  for start, char in enumerate(folded):
    if char not in _OPENERS:
      continue
    end = start + 1
    while True:
      scan, _ = _scan_sentinel(folded[start:end])
      if scan is _Scan.PARTIAL and end < len(folded):
        end += 1
        continue
      cut_short = _SENTINEL_WORD in folded[start:end]
      if scan is _Scan.COMPLETE or (scan is _Scan.PARTIAL and cut_short):
        for i in range(start, end):
          if folded[i] in _OPENERS:
            chars[i] = '('
          elif folded[i] in _CLOSERS:
            chars[i] = ')'
      break
  safe = ''.join(chars)
  return safe.replace(_SENTINEL_OPEN, '(').replace(_SENTINEL_CLOSE, ')')


class MetadataSplitter:
  """Incremental cut at the sentinel; see the module docstring."""

  def __init__(self) -> None:
    self._pending = ''
    self._folded = ''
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
    pending, self._pending, self._folded = self._pending, '', ''
    return pending

  def _push(self, char: str, out: list[str]) -> None:
    fold = _fold(char)
    if not self._pending:
      if fold in _OPENERS or fold == '`':
        self._pending, self._folded = char, fold
      else:
        out.append(char)
      return
    candidate, folded = self._pending + char, self._folded + fold
    scan, block_start = _scan_sentinel(folded)
    if scan is _Scan.PARTIAL:
      self._pending, self._folded = candidate, folded
      return
    self._pending, self._folded = '', ''
    if scan is _Scan.COMPLETE:
      self._block = []
      self._collect(candidate[block_start:])
      return
    # Not a sentinel: release its first character and rescan the rest
    # (it may start a real sentinel).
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


def _is_word(char: str) -> bool:
  return bool(char) and (char.isalnum() or char in '_-')


def _scan_ref(text: str) -> _Scan:
  """Whether `text` (starting with `[`, `(`, `V` or `v`) is a claim
  reference, a prefix of one, or neither. A bare reference is complete
  on the character after it (its terminator, not part of it)."""
  n = len(text)
  if n > REF_MAX_CHARS:
    return _Scan.INVALID
  closer = _REF_CLOSERS.get(text[0])
  i = 0
  if closer is not None:
    i = _skip(text, 1, _is_pad)
    if i - 1 > _PAD_MAX:
      return _Scan.INVALID
    if i == n:
      return _Scan.PARTIAL
  if text[i] not in 'Vv':
    return _Scan.INVALID
  i += 1
  if i == n:
    return _Scan.PARTIAL
  if text[i] != '-':
    return _Scan.INVALID
  i += 1
  j = _skip(text, i, _HEX.__contains__)
  if j - i > _MAX_DIGITS:
    return _Scan.INVALID
  if j == n:
    return _Scan.PARTIAL
  if j - i < _MIN_DIGITS:
    return _Scan.INVALID
  if closer is None:
    return _Scan.INVALID if _is_word(text[j]) else _Scan.COMPLETE
  i = _skip(text, j, _is_pad)
  if i - j > _PAD_MAX:
    return _Scan.INVALID
  if i == n:
    return _Scan.PARTIAL
  if text[i] == closer and i == n - 1:
    return _Scan.COMPLETE
  return _Scan.INVALID


class RefFilter:
  """Incremental claim reference remover; see the module docstring."""

  def __init__(self) -> None:
    self._pending = ''
    self._space = ''
    self._prev = ''
    self._after_ref = False
    self._out: list[str] = []

  def feed(self, text: str) -> str:
    """The visible part of `text` that can be released now."""
    for char in text:
      self._push(char)
    return self._take()

  def boundary(self) -> str:
    """Resolve a pending candidate at a word boundary (a removed legacy
    marker): a complete bare reference is dropped."""
    self._resolve()
    return self._take()

  def flush(self) -> str:
    """Release everything still buffered (the visible text ended)."""
    self._resolve()
    self._out.append(self._space)
    self._space = ''
    return self._take()

  def _push(self, char: str) -> None:
    if self._pending:
      candidate = self._pending + char
      scan = _scan_ref(candidate)
      if scan is _Scan.PARTIAL:
        self._pending = candidate
        return
      self._pending = ''
      if scan is _Scan.COMPLETE:
        self._after_ref = True
        if candidate[0] not in _REF_CLOSERS:
          self._push(char)
        return
      # Not a reference: release its first character, rescan the rest
      # (a bracket may be followed by a bare reference).
      self._emit(candidate[0])
      for rest in candidate[1:]:
        self._push(rest)
      return
    if self._after_ref:
      self._after_ref = False
      if char.isspace():
        if self._space or not self._prev or self._prev in _OPENING_PUNCT:
          return
      elif char in _CLOSING_PUNCT:
        self._space = ''
    if char.isspace():
      self._out.append(self._space)
      self._space = self._prev = char
      return
    starts_ref = char in 'Vv' and not _is_word(self._prev)
    if char in _REF_CLOSERS or starts_ref:
      self._pending = char
      return
    self._emit(char)

  def _emit(self, char: str) -> None:
    self._out.append(self._space)
    self._space = ''
    self._out.append(char)
    self._prev = char

  def _resolve(self) -> None:
    while self._pending:
      candidate, self._pending = self._pending, ''
      if _BARE_REF.fullmatch(candidate):
        self._after_ref = True
        continue
      self._emit(candidate[0])
      for rest in candidate[1:]:
        self._push(rest)

  def _take(self) -> str:
    out = ''.join(self._out)
    self._out.clear()
    return out


class CorrectionStream:
  """`MetadataSplitter` → `MarkerFilter` → `RefFilter` →
  `WordLimiter`: `feed`
  returns the visible text to publish, `metadata` the raw trailing
  block and `legacy_markers` the (non-resolving) inline markers that
  were removed."""

  def __init__(self, max_words: int, *, collect_after_limit: bool = False):
    self._splitter = MetadataSplitter()
    self._filter = MarkerFilter()
    self._refs = RefFilter()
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
    out = self._apply(self._filter.flush())
    return out + self._limit(self._refs.flush())

  def _apply(self, segments: list[Segment]) -> str:
    out: list[str] = []
    for segment in segments:
      if self._limiter.truncated:
        break
      if isinstance(segment, str):
        out.append(self._limit(self._refs.feed(segment)))
      else:
        self.legacy_markers.append(segment)
        out.append(self._limit(self._refs.boundary()))
    return ''.join(out)

  def _limit(self, text: str) -> str:
    if not text or self._limiter.truncated:
      return ''
    return self._limiter.feed(text)
