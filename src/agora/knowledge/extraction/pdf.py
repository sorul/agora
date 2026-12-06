"""PDF text extraction with pypdf, one segment per page with text.

Besides reading the text layer, the extraction repairs what is known to
go wrong with real programmes, and reports it (`ExtractionQuality`):

* Fonts with neither `/ToUnicode` nor `/Encoding` are decoded by pypdf
  byte for byte as Latin-1. When such a font emits characters genuine
  text never has (C1 controls, `GESTIîN`) and reading its codes as
  MacRoman removes them, the font is re-read as `/MacRomanEncoding`.
  Only the in-memory reader is changed, never the uploaded file, and
  only fonts that showed the defect: correctly mapped text is untouched.
* `repair_mojibake` cleans whatever signature is left at text level.
* Running headers/footers are removed and wrapped lines joined
  (`layout.py`); page numbers of the segments are preserved.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

from pypdf import PageObject, PdfReader
from pypdf.generic import DictionaryObject, NameObject

from agora.knowledge.errors import (
  CorruptedDocumentError,
  EmptyDocumentError,
  ScannedDocumentError,
)
from agora.knowledge.extraction.layout import (
  join_wrapped_lines,
  strip_running_lines,
)
from agora.knowledge.extraction.mojibake import (
  has_mojibake_signature,
  mac_roman,
  repair_mojibake,
)
from agora.knowledge.extraction.normalize import normalize_text
from agora.knowledge.models import (
  DocumentFormat,
  ExtractedDocument,
  ExtractedSegment,
)
from agora.knowledge.quality import ExtractionQuality, count_characters

logger = logging.getLogger(__name__)

_MAC_ROMAN = NameObject('/MacRomanEncoding')


@dataclass(frozen=True)
class PdfExtraction:
  """The extracted document and the quality of its extraction."""

  document: ExtractedDocument
  quality: ExtractionQuality


@dataclass
class _FontText:
  font: DictionaryObject
  parts: list[str] = field(default_factory=list)


def extract_pdf(data: bytes) -> ExtractedDocument:
  """Extract page texts keeping 1-based page numbers.

  Pages without a text layer are skipped; a PDF where every page lacks
  text is reported as scanned (no OCR is attempted). A suspicious
  extraction is logged as a warning.
  """
  return extract_pdf_with_quality(data).document


def extract_pdf_with_quality(data: bytes) -> PdfExtraction:
  """`extract_pdf` plus its `ExtractionQuality` report."""
  try:
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(''):
      raise CorruptedDocumentError('the PDF is password protected')
    raw, fonts = _read_pages(reader)
    repaired_fonts = _repair_fonts(fonts)
    texts = _read_texts(reader) if repaired_fonts else raw
  except CorruptedDocumentError:
    raise
  except Exception as error:
    raise CorruptedDocumentError('the PDF could not be read') from error
  if not texts:
    raise EmptyDocumentError('the PDF has no pages')
  signature = any(has_mojibake_signature(text) for text in texts)
  pages = [
    normalize_text(repair_mojibake(text, signature=signature)) for text in texts
  ]
  pages, removed = strip_running_lines(pages)
  joins = 0
  segments: list[ExtractedSegment] = []
  for number, page in enumerate(pages, start=1):
    text, count = join_wrapped_lines(page)
    joins += count
    if text:
      segments.append(ExtractedSegment(text=text, page=number))
  if not segments:
    raise ScannedDocumentError(
      'the PDF has no text layer (scanned documents are not supported)'
    )
  quality = ExtractionQuality(
    before=count_characters(''.join(raw)),
    after=count_characters(''.join(s.text for s in segments)),
    repaired_fonts=repaired_fonts,
    removed_running_lines=removed,
    joined_lines=joins,
  )
  _log_quality(quality)
  document = ExtractedDocument(
    format=DocumentFormat.PDF,
    segments=tuple(segments),
    page_count=len(texts),
  )
  return PdfExtraction(document=document, quality=quality)


def extract_pdf_raw_pages(data: bytes) -> list[str]:
  """Page texts exactly as pypdf returns them, with no repair: the
  extraction before Phase 6.1, kept for diagnostics and benchmarks."""
  try:
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(''):
      raise CorruptedDocumentError('the PDF is password protected')
    return _read_texts(reader)
  except CorruptedDocumentError:
    raise
  except Exception as error:
    raise CorruptedDocumentError('the PDF could not be read') from error


def _log_quality(quality: ExtractionQuality) -> None:
  if quality.suspicious:
    logger.warning('suspicious PDF extraction: %s', quality.summary())
  elif quality.was_suspicious:
    logger.info('PDF extraction repaired: %s', quality.summary())


def _read_texts(reader: PdfReader) -> list[str]:
  return [page.extract_text() or '' for page in reader.pages]


def _read_pages(reader: PdfReader) -> tuple[list[str], list[_FontText]]:
  """Page texts plus the text each font without a Unicode mapping
  emitted (fonts with `/ToUnicode` or `/Encoding` are not collected)."""
  fonts: dict[int, _FontText] = {}
  texts = [_read_page(page, fonts) for page in reader.pages]
  return texts, list(fonts.values())


def _read_page(page: PageObject, fonts: dict[int, _FontText]) -> str:
  def visit(text: str, _cm: Any, _tm: Any, font: Any, _size: Any) -> None:
    if text and _unmapped(font):
      fonts.setdefault(id(font), _FontText(font)).parts.append(text)

  visitor: Callable[[Any, Any, Any, Any, Any], None] = visit
  return page.extract_text(visitor_text=visitor) or ''


def _unmapped(font: Any) -> bool:
  return (
    isinstance(font, DictionaryObject)
    and font.get('/Subtype') == '/TrueType'
    and '/ToUnicode' not in font
    and '/Encoding' not in font
  )


def _repair_fonts(fonts: list[_FontText]) -> int:
  """Mark as MacRoman the unmapped fonts whose own text has suspicious
  characters (C1 controls, `GESTIîN` case anomalies) and fewer of them
  when read as MacRoman; returns how many were marked. Fonts whose text
  is clean, or not cleaner as MacRoman, are left alone.
  """
  repaired = 0
  for entry in fonts:
    text = ''.join(entry.parts)
    as_mac = ''.join(mac_roman(ch) for ch in text)
    if as_mac == text:
      continue
    before = count_characters(text).suspicious
    if count_characters(as_mac).suspicious < before:
      entry.font[NameObject('/Encoding')] = _MAC_ROMAN
      repaired += 1
  return repaired
