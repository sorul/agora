"""PDF text extraction with pypdf, one segment per page with text."""

from io import BytesIO

from pypdf import PdfReader

from agora.knowledge.errors import (
  CorruptedDocumentError,
  EmptyDocumentError,
  ScannedDocumentError,
)
from agora.knowledge.extraction.normalize import normalize_text
from agora.knowledge.models import (
  DocumentFormat,
  ExtractedDocument,
  ExtractedSegment,
)


def extract_pdf(data: bytes) -> ExtractedDocument:
  """Extract page texts keeping 1-based page numbers.

  Pages without a text layer are skipped; a PDF where every page lacks
  text is reported as scanned (no OCR is attempted).
  """
  try:
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(''):
      raise CorruptedDocumentError('the PDF is password protected')
    texts = [page.extract_text() or '' for page in reader.pages]
  except CorruptedDocumentError:
    raise
  except Exception as error:
    raise CorruptedDocumentError('the PDF could not be read') from error
  if not texts:
    raise EmptyDocumentError('the PDF has no pages')
  segments = tuple(
    ExtractedSegment(text=text, page=number)
    for number, raw in enumerate(texts, start=1)
    if (text := normalize_text(raw))
  )
  if not segments:
    raise ScannedDocumentError(
      'the PDF has no text layer (scanned documents are not supported)'
    )
  return ExtractedDocument(
    format=DocumentFormat.PDF, segments=segments, page_count=len(texts)
  )
