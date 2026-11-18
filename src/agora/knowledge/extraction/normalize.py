"""Whitespace normalization shared by all extractors."""

import re

_EXTRA_BREAKS = re.compile(r'\n{3,}')


def normalize_text(text: str) -> str:
  """Collapse runs of spaces inside lines and keep paragraph breaks.

  Line breaks are preserved, three or more become one blank line, and the
  result is stripped. NUL characters are dropped.
  """
  text = text.replace('\r\n', '\n').replace('\r', '\n').replace('\x00', '')
  lines = [' '.join(line.split()) for line in text.split('\n')]
  return _EXTRA_BREAKS.sub('\n\n', '\n'.join(lines)).strip()
