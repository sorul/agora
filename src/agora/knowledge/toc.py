"""Table-of-contents detection for retrieved passages.

A table of contents matches many queries (it lists every topic) but
supports none. It is recognized by layout, not by vocabulary: many page
references (`- Pág. 12`, dot leaders `...... 49`, a title ending in a
page number) in a short text with few sentences. Works on stored chunk
texts, so an existing index needs no reindexing.
"""

import re

_PAGE_REFERENCE = re.compile(
  r'(?:\.{4,}|…{2,}|\s[-\u2013\u2014]\s*p[áa]g(?:ina)?s?\.?'
  r'|\bp[áa]g(?:ina)?s?\.)\s*\d{1,4}\b',
  re.IGNORECASE,
)
# A line made of a title and a final page number (no dot leader).
_TITLE_PAGE_LINE = re.compile(
  r'^[^\W\d_][^\n]{2,150}?[^\W\d_.,;:]\s+\d{1,3}\s*$', re.MULTILINE
)
_NUMBERED_HEADING = re.compile(r'(?:^|\s)\d{1,2}(?:\.\d{1,2})+\.?\s+\S')
_SENTENCE_END = re.compile(r'[^\W\d_]{2}[.!?](?:\s|$)')

MIN_REFERENCES = 3
# At least one page reference every this many words.
WORDS_PER_REFERENCE = 25


def page_references(text: str) -> int:
  """Page references: explicit, dot leaders and title lines."""
  return len(_PAGE_REFERENCE.findall(text)) + len(
    _TITLE_PAGE_LINE.findall(text)
  )


def is_table_of_contents(text: str) -> bool:
  """True for text laid out as a table of contents.

  Needs `MIN_REFERENCES` page references, one per `WORDS_PER_REFERENCE`
  words at least, and fewer sentences than references plus numbered
  headings (prose citing pages still reads as sentences).
  """
  references = page_references(text)
  if references < MIN_REFERENCES:
    return False
  words = len(text.split())
  if references * WORDS_PER_REFERENCE < words:
    return False
  headings = len(_NUMBERED_HEADING.findall(text))
  return len(_SENTENCE_END.findall(text)) < references + headings
