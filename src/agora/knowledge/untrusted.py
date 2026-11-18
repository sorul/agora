"""Neutralization of untrusted text (passages, interventions) in prompts.

Every `<`/`>` becomes a single guillemet, so untrusted text can neither
open nor close a prompt block nor fake any other tag, and marker-like
sequences such as `[F3]` become `(F3)`, so a document cannot pose as a
citable marker. Both replacements keep the text length, so an index in
the neutralized text is the same index in the original.
"""

import re
from functools import cache

SAFE_LT = '\u2039'
SAFE_GT = '\u203a'


@cache
def _marker_like(letters: str) -> re.Pattern[str]:
  return re.compile(rf'\[(\s*[{re.escape(letters)}]\d+[^\]]*)\]')


def neutralize_tags(text: str) -> str:
  """`text` with angle brackets replaced by single guillemets."""
  return text.replace('<', SAFE_LT).replace('>', SAFE_GT)


def neutralize_passage(text: str, *, marker_letters: str = 'F') -> str:
  """Text that cannot close a block nor pose as a `[<letter>n]` marker."""
  return _marker_like(marker_letters).sub(r'(\1)', neutralize_tags(text))
