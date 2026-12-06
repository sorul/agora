"""Text-level repair of MacRoman codes decoded as Latin-1.

A PDF font with neither `/ToUnicode` nor `/Encoding` leaves the reader
guessing; pypdf then maps each byte to the same Latin-1 code point. When
the producer used MacRoman, lowercase accents land on C1 controls
(`0x97` is `ó`) and uppercase letters on genuine-looking Latin-1 letters
(`0xEE` reads `î` but is `Ó`). `pdf.py` fixes that per font; this module
is the text-level safety net, also used to fold already indexed text.

Only text carrying the *signature* (at least one C1 control, which never
occurs in genuine text) is touched. C1 controls are always remapped. The
Latin-1 look-alikes are ambiguous, because the same document may hold
correct text from other fonts, so they are remapped only in a context
that genuine text does not produce: a lowercase `î` inside an uppercase
word, a stray `Ñ` beside lowercase text, paired `Ò...Ó` quotes.
"""

import re

_C1 = re.compile('[\x80-\x9f]')
_UPPER = 'A-ZÁÉÍÓÚÑÜ'
# MacRoman uppercase vowels read as Latin-1: ç Á, ê Í, î Ó, ò Ú.
_UPPER_LOOKALIKE = re.compile(
  rf'(?:(?<=[{_UPPER}])[çêîò](?![a-zà-ÿ]))'
  rf'|(?:(?<![a-zà-ÿ])[çêîò](?=[{_UPPER}]))'
)
# MacRoman em dash (0xD1) read as `Ñ` outside an uppercase word. A
# word-initial `Ñ` before lowercase is kept only for the few Spanish
# roots that start with ñ (`El Ñandú`); `plurianual Ñrevisable` is a dash.
_N_ROOTS = 'andú|andu|oñ|oqui|u\\b|ame|apa|ato|iqui'
_EM_DASH = re.compile(rf'(?<![{_UPPER}])Ñ(?![{_UPPER}])(?!(?:{_N_ROOTS}))')
# MacRoman ellipsis (0xC9) read as `É` right after a word, before no letter.
_ELLIPSIS = re.compile(r'(?<=[a-zà-ÿ])É(?![^\W\d_])')
# Paired quotes: opening after a non-letter, closing before a non-letter,
# around text with lowercase letters (Catalan `ÒPERA … FUNDACIÓ` stays).
_DOUBLE_QUOTES = re.compile(
  rf'(?<![^\W\d_])Ò(?=[^ÒÓ\n]*[a-zà-ÿ])([^ÒÓ\n]{{1,300}})'
  rf'(?<![{_UPPER}])Ó(?![^\W\d_])'
)
_SINGLE_QUOTES = re.compile(
  rf'(?<![^\W\d_])Ô(?=[^ÔÕ\n]*[a-zà-ÿ])([^ÔÕ\n]{{1,300}})'
  rf'(?<![{_UPPER}])Õ(?![^\W\d_])'
)


def has_mojibake_signature(text: str) -> bool:
  """True when `text` holds C1 controls, which genuine text never has."""
  return _C1.search(text) is not None


def mac_roman(char: str) -> str:
  """`char` re-decoded as the MacRoman byte it was read from."""
  code = ord(char)
  if code > 0xFF:
    return char
  return bytes([code]).decode('mac_roman')


def _remap(match: re.Match[str]) -> str:
  return mac_roman(match.group())


def repair_mojibake(text: str, *, signature: bool | None = None) -> str:
  """Repair MacRoman-as-Latin-1 text.

  `signature` says whether the whole document carries the signature (a
  heading-only page has no C1 of its own); `None` checks `text` itself.
  Without it the text is returned unchanged.
  """
  if signature is None:
    signature = has_mojibake_signature(text)
  if not signature:
    return text
  text = _C1.sub(_remap, text)
  text = _UPPER_LOOKALIKE.sub(_remap, text)
  text = _EM_DASH.sub('—', text)
  text = _ELLIPSIS.sub('…', text)
  text = _DOUBLE_QUOTES.sub(r'“\1”', text)
  return _SINGLE_QUOTES.sub('\u2018\\1\u2019', text)
