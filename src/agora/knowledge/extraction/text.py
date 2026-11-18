"""Plain text and Markdown extraction."""

import re

from agora.knowledge.errors import CorruptedDocumentError, EmptyDocumentError
from agora.knowledge.extraction.normalize import normalize_text
from agora.knowledge.extraction.sections import SectionBuilder
from agora.knowledge.models import (
  DocumentFormat,
  ExtractedDocument,
  ExtractedSegment,
)

_HEADING = re.compile(r'^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$')
_FENCE = re.compile(r'^ {0,3}(```|~~~)')
_UTF16_BOMS = (b'\xff\xfe', b'\xfe\xff')


def decode_text(data: bytes) -> str:
  """Decode UTF-8 (with or without BOM) or UTF-16 with BOM, falling back
  to Latin-1. Binary content (NUL bytes) is rejected as corrupted."""
  if data.startswith(_UTF16_BOMS):
    try:
      return data.decode('utf-16')
    except UnicodeDecodeError as error:
      raise CorruptedDocumentError('invalid UTF-16 text') from error
  if b'\x00' in data:
    raise CorruptedDocumentError('the file contains binary data')
  try:
    return data.decode('utf-8-sig')
  except UnicodeDecodeError:
    return data.decode('latin-1')


def extract_txt(data: bytes) -> ExtractedDocument:
  """The whole text as one segment without page or section."""
  text = normalize_text(decode_text(data))
  if not text:
    raise EmptyDocumentError('the text file is empty')
  return ExtractedDocument(
    format=DocumentFormat.TXT, segments=(ExtractedSegment(text=text),)
  )


def extract_markdown(data: bytes) -> ExtractedDocument:
  """Split on ATX headings (`#` .. `######`) outside fenced code blocks;
  the Markdown body is kept verbatim apart from whitespace normalization."""
  builder = SectionBuilder()
  lines: list[str] = []
  in_fence = False
  for line in decode_text(data).splitlines():
    if _FENCE.match(line):
      in_fence = not in_fence
    heading = None if in_fence else _HEADING.match(line)
    if heading is None:
      lines.append(line)
      continue
    builder.add('\n'.join(lines))
    lines = []
    builder.start_section(normalize_text(heading.group(1)) or None)
  builder.add('\n'.join(lines))
  return ExtractedDocument(
    format=DocumentFormat.MARKDOWN, segments=builder.segments()
  )
