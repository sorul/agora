"""Page layout cleanup for paginated extractions (PDF).

Two generic repairs, applied to whitespace-normalized page texts:

* `strip_running_lines` drops repeated headers and footers: short lines
  found near the top or bottom of many pages, or of a run of consecutive
  pages (a section's running title). Digits are ignored when comparing,
  so page numbers (`12`, `Página 3 de 40`) are running lines too. Page
  numbers of the segments are kept: only the printed line goes.
* `join_wrapped_lines` joins a line that continues on the next one: a
  word hyphenated across the break (`anti-` / `cipada`) or a sentence
  wrapped before a lowercase word. Blank lines (paragraph breaks) and
  lines that start with an uppercase letter or a list marker are kept.
"""

import math
import re
from collections import defaultdict
from collections.abc import Sequence

# Non-empty lines inspected at the top and at the bottom of each page.
ZONE_LINES = 3
# A line on at least this share of the pages is a running line...
RUNNING_SHARE = 0.5
# ...and so is one on this many consecutive pages.
RUNNING_RUN = 3
_MAX_RUNNING_CHARS = 100
# Lines of at most this many words compare without their digits.
SHORT_LINE_WORDS = 4

_DIGITS = re.compile(r'\d+')
_LOWER = 'a-zà-ÿ'
_HYPHENATED = re.compile(rf'[{_LOWER}A-ZÁÉÍÓÚÑÜ] ?-$')
_LIST_ITEM = re.compile(r'^(?:\d{1,3}[.)]|[-•·▪●◦*])\s')


def _line_key(line: str) -> str:
  """Comparison key; digits are ignored only in short lines (page
  numbers, `Página 3 de 40`), so numbered body lines stay distinct."""
  words = line.split()
  key = ' '.join(words).casefold()
  if len(words) > SHORT_LINE_WORDS:
    return key
  return _DIGITS.sub('#', key)


def _zone(lines: Sequence[str]) -> list[int]:
  filled = [n for n, line in enumerate(lines) if line.strip()]
  return sorted({*filled[:ZONE_LINES], *filled[-ZONE_LINES:]})


def _candidate(key: str) -> bool:
  return 0 < len(key) <= _MAX_RUNNING_CHARS and any(
    ch.isalnum() or ch == '#' for ch in key
  )


def _longest_run(pages: Sequence[int]) -> int:
  best = run = 0
  previous = -2
  for page in pages:
    run = run + 1 if page == previous + 1 else 1
    best = max(best, run)
    previous = page
  return best


def strip_running_lines(pages: Sequence[str]) -> tuple[list[str], int]:
  """Pages without their running headers and footers, and the number of
  lines removed. Documents of fewer than `RUNNING_RUN` pages with text
  are returned unchanged."""
  split = [page.split('\n') for page in pages]
  with_text = [n for n, page in enumerate(pages) if page.strip()]
  if len(with_text) < RUNNING_RUN:
    return list(pages), 0
  seen: dict[str, list[int]] = defaultdict(list)
  for number, lines in enumerate(split):
    keys = {_line_key(lines[n]) for n in _zone(lines)}
    for key in keys:
      if _candidate(key):
        seen[key].append(number)
  needed = max(RUNNING_RUN, math.ceil(len(with_text) * RUNNING_SHARE))
  running = {
    key
    for key, found in seen.items()
    if len(found) >= needed or _longest_run(found) >= RUNNING_RUN
  }
  cleaned: list[str] = []
  removed = 0
  for lines in split:
    drop = {n for n in _zone(lines) if _line_key(lines[n]) in running}
    removed += len(drop)
    kept = [line for n, line in enumerate(lines) if n not in drop]
    cleaned.append('\n'.join(kept).strip())
  return cleaned, removed


def _continues(previous: str, line: str) -> bool:
  if not previous or not line or _LIST_ITEM.match(line):
    return False
  return line[0].islower()


def join_wrapped_lines(text: str) -> tuple[str, int]:
  """`text` with wrapped lines joined, and the number of joins."""
  joined: list[str] = []
  count = 0
  for line in text.split('\n'):
    previous = joined[-1] if joined else ''
    if not _continues(previous, line):
      joined.append(line)
      continue
    count += 1
    if _HYPHENATED.search(previous):
      joined[-1] = previous[:-1].rstrip() + line
    else:
      joined[-1] = f'{previous} {line}'
  return '\n'.join(joined), count
