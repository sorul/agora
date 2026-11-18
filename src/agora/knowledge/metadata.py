"""Temporal metadata of documents: validated edits and source versions.

Metadata (`publication_date`, `effective_date`, `document_version`,
`source_title`) is only ever provided by the user, never parsed from a
filename or a document's content. Editing it changes neither the
document id, its chunks nor its vectors: it lives in SQLite only and is
joined by `document_id` wherever passages are rendered or verified.

Documents sharing a `source_key` (case-folded, trimmed `source_title`)
and the same party are versions of one source. Versions are ordered by
publication date when known (unknown last), never by upload time.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict

from agora.knowledge.models import (
  Document,
  clean_title,
  clean_version,
  parse_iso_date,
)

METADATA_FIELDS = (
  'publication_date',
  'effective_date',
  'document_version',
  'source_title',
)
UNKNOWN_FIELD = 'Campo desconocido.'

_CLEANERS: dict[str, Callable[[object], Any]] = {
  'publication_date': parse_iso_date,
  'effective_date': parse_iso_date,
  'document_version': clean_version,
  'source_title': clean_title,
}


class MetadataFieldError(ValueError):
  """A metadata field is invalid; `message` is user-facing Spanish."""

  def __init__(self, field: str, message: str) -> None:
    super().__init__(f'{field}: {message}')
    self.field = field
    self.message = message


def parse_metadata(raw: Mapping[str, object]) -> dict[str, Any]:
  """Validated values of the provided fields; `None` (or blank) clears
  a field. Raises `MetadataFieldError` on the first invalid field."""
  values: dict[str, Any] = {}
  for field, value in raw.items():
    cleaner = _CLEANERS.get(field)
    if cleaner is None:
      raise MetadataFieldError(field, UNKNOWN_FIELD)
    try:
      values[field] = cleaner(value)
    except ValueError as error:
      raise MetadataFieldError(field, str(error)) from None
  return values


def metadata_changes(
  document: Document, values: Mapping[str, Any]
) -> dict[str, Any]:
  """The subset of `values` that differs from the stored metadata."""
  return {
    field: value
    for field, value in values.items()
    if getattr(document, field) != value
  }


class DocumentVersion(BaseModel):
  """Another version of the same source."""

  model_config = ConfigDict(frozen=True)

  document_id: str
  filename: str
  publication_date: date | None = None
  document_version: str | None = None


class SourceVersions(BaseModel):
  """The other versions of a document's source, oldest dated first.

  `ambiguous` is set for review when versions exist but some lack a
  publication date, or two share a date with different version labels:
  their chronological order cannot be established."""

  model_config = ConfigDict(frozen=True)

  versions: tuple[DocumentVersion, ...] = ()
  ambiguous: bool = False


def _order_key(document: Document) -> tuple[bool, date, str, str]:
  return (
    document.publication_date is None,
    document.publication_date or date.min,
    document.document_version or '',
    document.id,
  )


def order_versions(documents: Iterable[Document]) -> list[Document]:
  """Dated versions first (oldest to newest), then undated ones."""
  return sorted(documents, key=_order_key)


def same_source(a: Document, b: Document) -> bool:
  key = a.source_key
  return key is not None and key == b.source_key and a.party_id == b.party_id


def source_versions(
  document: Document, corpus: Sequence[Document]
) -> SourceVersions:
  """The versions of `document`'s source in `corpus`, excluding itself."""
  group = [d for d in corpus if d.id == document.id or same_source(document, d)]
  if not any(d.id == document.id for d in group):
    group.append(document)
  siblings = [d for d in order_versions(group) if d.id != document.id]
  if not siblings:
    return SourceVersions()
  return SourceVersions(
    versions=tuple(
      DocumentVersion(
        document_id=d.id,
        filename=d.filename,
        publication_date=d.publication_date,
        document_version=d.document_version,
      )
      for d in siblings
    ),
    ambiguous=_ambiguous(group),
  )


def _ambiguous(group: Sequence[Document]) -> bool:
  if any(d.publication_date is None for d in group):
    return True
  labels: dict[date, set[str | None]] = {}
  for d in group:
    assert d.publication_date is not None
    labels.setdefault(d.publication_date, set()).add(d.document_version)
  return any(len(versions) > 1 for versions in labels.values())
