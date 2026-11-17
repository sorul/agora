"""Errors raised by the knowledge feature, independent of any adapter."""

from agora.knowledge.models import IngestionErrorCode


class ExtractionError(ValueError):
  """Text could not be extracted from a document; `code` is persisted."""

  code: IngestionErrorCode = IngestionErrorCode.CORRUPTED


class EmptyDocumentError(ExtractionError):
  """The document has no text after extraction."""

  code = IngestionErrorCode.EMPTY


class CorruptedDocumentError(ExtractionError):
  """The document bytes cannot be parsed as their declared format."""

  code = IngestionErrorCode.CORRUPTED


class UnsupportedFormatError(ExtractionError):
  """The document format is not one of PDF, TXT, Markdown or DOCX."""

  code = IngestionErrorCode.UNSUPPORTED


class ScannedDocumentError(ExtractionError):
  """The PDF has pages but no text layer; OCR is out of scope."""

  code = IngestionErrorCode.SCANNED


class DocumentTooLargeError(ExtractionError):
  """The document exceeds the configured upload size."""

  code = IngestionErrorCode.TOO_LARGE


class DocumentNotFoundError(LookupError):
  """The referenced document does not exist."""


class DuplicateDocumentError(ValueError):
  """The same content is already stored under another document identity."""

  def __init__(self, duplicate_of: str) -> None:
    super().__init__(f'content already stored as document {duplicate_of}')
    self.duplicate_of = duplicate_of


class ManagedCopyMissingError(LookupError):
  """The managed copy of a stored document is gone; upload it again."""


class ExternalSourceDisabledError(PermissionError):
  """Web search or another non-local source was requested; only the local
  corpus may be used in this phase."""


class KnowledgeUnavailableError(RuntimeError):
  """The local knowledge stack (embedding model or vector index) could not
  be initialized, e.g. the model is not cached and downloads are off."""
