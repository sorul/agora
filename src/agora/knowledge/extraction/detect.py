"""Format detection by extension, checked against magic bytes."""

from pathlib import PurePath

from agora.knowledge.errors import (
  CorruptedDocumentError,
  UnsupportedFormatError,
)
from agora.knowledge.models import DocumentFormat

_EXTENSIONS = {
  '.pdf': DocumentFormat.PDF,
  '.txt': DocumentFormat.TXT,
  '.md': DocumentFormat.MARKDOWN,
  '.markdown': DocumentFormat.MARKDOWN,
  '.docx': DocumentFormat.DOCX,
}

_MAGIC = {
  DocumentFormat.PDF: b'%PDF-',
  DocumentFormat.DOCX: b'PK\x03\x04',
}


def format_for_filename(filename: str) -> DocumentFormat:
  """The format declared by the extension; raises when unsupported."""
  suffix = PurePath(filename).suffix.lower()
  try:
    return _EXTENSIONS[suffix]
  except KeyError:
    raise UnsupportedFormatError(
      f'unsupported file type {suffix or "(none)"}'
    ) from None


def detect_format(filename: str, data: bytes) -> DocumentFormat:
  """Format from the extension; binary formats must carry their magic
  bytes, otherwise the file is reported as corrupted."""
  document_format = format_for_filename(filename)
  if not _has_magic(document_format, data):
    raise CorruptedDocumentError(
      f'{filename} is not a valid {document_format.value} file'
    )
  return document_format


def _has_magic(document_format: DocumentFormat, data: bytes) -> bool:
  magic = _MAGIC.get(document_format)
  if magic is None:
    return True
  if document_format is DocumentFormat.PDF:
    # Readers accept a few junk bytes before the header.
    return magic in data[:1024]
  return data.startswith(magic)
