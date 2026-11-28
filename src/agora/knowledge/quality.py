"""Extraction quality signals: counts of characters that valid text never
contains, so a broken font mapping is detected instead of silently stored.

The counters are deliberately conservative. C1 control characters
(U+0080-U+009F), the Unicode replacement character and other control
characters never occur in genuine document text. A *case anomaly* is a
lowercase non-ASCII letter inside an otherwise uppercase word (the
`GESTIîN` pattern left by a MacRoman font read as Latin-1).
"""

import re

from pydantic import BaseModel, ConfigDict

_C1 = re.compile('[\x80-\x9f]')
_REPLACEMENT = '�'
# Controls other than tab and newline (C1 is counted on its own).
_CONTROL = re.compile('[\x00-\x08\x0b-\x1f\x7f]')
_CASE_ANOMALY = re.compile(r'(?<=[A-ZÁÉÍÓÚÑÜ])[à-ÿ](?=[A-ZÁÉÍÓÚÑÜ])')

# Suspicious characters per 10,000 characters that flag an extraction.
SUSPICIOUS_PER_10K = 5.0


class CharacterCounts(BaseModel):
  """Suspicious character counts of one text."""

  model_config = ConfigDict(frozen=True)

  chars: int = 0
  c1_controls: int = 0
  replacement: int = 0
  controls: int = 0
  case_anomalies: int = 0

  @property
  def suspicious(self) -> int:
    return (
      self.c1_controls + self.replacement + self.controls + self.case_anomalies
    )


def count_characters(text: str) -> CharacterCounts:
  """Count the characters that genuine text never contains."""
  return CharacterCounts(
    chars=len(text),
    c1_controls=len(_C1.findall(text)),
    replacement=text.count(_REPLACEMENT),
    controls=len(_CONTROL.findall(text)),
    case_anomalies=len(_CASE_ANOMALY.findall(text)),
  )


def is_suspicious(counts: CharacterCounts) -> bool:
  """More than `SUSPICIOUS_PER_10K` suspicious characters per 10k, or any
  replacement character (a glyph the extractor could not map)."""
  if counts.replacement:
    return True
  if not counts.chars:
    return False
  return counts.suspicious * 10_000 / counts.chars > SUSPICIOUS_PER_10K


class ExtractionQuality(BaseModel):
  """What an extraction looked like before and after the repairs.

  `before` counts the raw extractor output, `after` the stored text.
  `repaired_fonts` is the number of PDF fonts re-decoded as MacRoman,
  `removed_running_lines` the repeated header/footer lines dropped and
  `joined_lines` the wrapped or hyphenated line breaks joined.
  `suspicious` refers to the final text: it stays `True` when the
  repairs could not clean it, and is logged as a warning.
  """

  model_config = ConfigDict(frozen=True)

  before: CharacterCounts
  after: CharacterCounts
  repaired_fonts: int = 0
  removed_running_lines: int = 0
  joined_lines: int = 0

  @property
  def suspicious(self) -> bool:
    return is_suspicious(self.after)

  @property
  def was_suspicious(self) -> bool:
    return is_suspicious(self.before)

  def summary(self) -> str:
    """One line for logs and the reprocessing report."""
    return (
      f'suspicious chars {self.before.suspicious} -> '
      f'{self.after.suspicious} (C1 {self.before.c1_controls} -> '
      f'{self.after.c1_controls}, replacement {self.before.replacement} -> '
      f'{self.after.replacement}, case anomalies '
      f'{self.before.case_anomalies} -> {self.after.case_anomalies}); '
      f'repaired fonts {self.repaired_fonts}; running lines removed '
      f'{self.removed_running_lines}; line breaks joined {self.joined_lines}'
      f'; suspicious {"yes" if self.suspicious else "no"}'
    )
