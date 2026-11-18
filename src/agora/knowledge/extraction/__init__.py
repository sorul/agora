"""Local text extraction for PDF, TXT, Markdown and DOCX documents."""

from collections.abc import Callable

from agora.knowledge.errors import EmptyDocumentError
from agora.knowledge.extraction.detect import (
  detect_format,
  format_for_filename,
)
from agora.knowledge.extraction.pdf import extract_pdf
from agora.knowledge.extraction.text import extract_markdown, extract_txt
from agora.knowledge.extraction.word import extract_docx
from agora.knowledge.models import DocumentFormat, ExtractedDocument

__all__ = ['LocalTextExtractor', 'detect_format', 'extract_document']

_EXTRACTORS: dict[DocumentFormat, Callable[[bytes], ExtractedDocument]] = {
  DocumentFormat.PDF: extract_pdf,
  DocumentFormat.TXT: extract_txt,
  DocumentFormat.MARKDOWN: extract_markdown,
  DocumentFormat.DOCX: extract_docx,
}


def extract_document(data: bytes, filename: str) -> ExtractedDocument:
  """Detect the format and extract normalized segments.

  Raises `UnsupportedFormatError`, `EmptyDocumentError`,
  `CorruptedDocumentError` or `ScannedDocumentError`.
  """
  if not data.strip():
    # Unsupported types keep that error even when empty.
    format_for_filename(filename)
    raise EmptyDocumentError(f'{filename} is empty')
  return _EXTRACTORS[detect_format(filename, data)](data)


class LocalTextExtractor:
  """`TextExtractor` backed by the local parsers of this package."""

  def extract(self, data: bytes, filename: str) -> ExtractedDocument:
    return extract_document(data, filename)
