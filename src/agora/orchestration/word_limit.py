"""Streaming word limit for generated interventions.

A word is a maximal run of non-whitespace characters (`\\S+`, Unicode
aware), so punctuation such as '¿', '¡', '…' or '»' stays attached to the
word it touches. `WordLimiter` is fed the deltas of a stream and returns
the part of each delta that may be emitted:

- never more than `max_words` words, and never part of word N+1;
- leading whitespace and whitespace after the last emitted word are held
  back, and dropped if no further word is emitted, so the emitted text is
  already trimmed and equals what gets persisted;
- once word N+1 starts, `truncated` becomes true and every later delta
  is swallowed: callers should stop consuming and close the stream.
"""


class WordLimiter:
  """Pure, incremental word limiter; see the module docstring."""

  def __init__(self, max_words: int) -> None:
    if max_words < 1:
      raise ValueError('max_words must be at least 1')
    self._max_words = max_words
    self._words = 0
    self._in_word = False
    self._held_whitespace: list[str] = []
    self._emitted: list[str] = []
    self.truncated = False

  @property
  def text(self) -> str:
    """Everything emitted so far."""
    return ''.join(self._emitted)

  @property
  def word_count(self) -> int:
    return self._words

  def feed(self, delta: str) -> str:
    """Return the part of `delta` that may be emitted now."""
    if self.truncated:
      return ''
    out: list[str] = []
    for char in delta:
      if char.isspace():
        self._in_word = False
        if self._words:
          self._held_whitespace.append(char)
        continue
      if not self._in_word:
        if self._words == self._max_words:
          self.truncated = True
          break
        self._words += 1
        self._in_word = True
        out.extend(self._held_whitespace)
        self._held_whitespace.clear()
      out.append(char)
    emitted = ''.join(out)
    if emitted:
      self._emitted.append(emitted)
    return emitted
