"""Temporal metadata of documents: validated edits and source versions.

Metadata (`publication_date`, `effective_date`, `document_version`,
`source_title`) is only ever provided by the user, never parsed from a
filename or a document's content. Editing it changes neither the
document id, its chunks nor its vectors: it lives in SQLite only and is
joined by `document_id` wherever passages are rendered or verified.

Documents sharing a `source_key` (case-folded, trimmed `source_title`)
and the same party are versions of one source. Versions are ordered by
publication date when known (unknown last), never by upload time.

`format_source_metadata` is the single rendering of that metadata in
prompts: both the spokesperson evidence block and the fact-checker show
exactly the same text for the same document.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict

from agora.knowledge.models import (
  DOCUMENT_VERSION_MAX_CHARS,
  SOURCE_TITLE_MAX_CHARS,
  Document,
  SourceContext,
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
UNKNOWN_VALUE = 'desconocida'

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


def source_context(
  document: Document, corpus: Iterable[Document]
) -> SourceContext:
  """`document`'s metadata; `corpus` tells whether it has other versions."""
  return SourceContext(
    publication_date=document.publication_date,
    effective_date=document.effective_date,
    document_version=document.document_version,
    source_title=document.source_title,
    source_key=document.source_key,
    party_id=document.party_id,
    has_versions=any(
      other.id != document.id and same_source(document, other)
      for other in corpus
    ),
  )


def format_source_metadata(
  source: SourceContext | None,
  clean: Callable[[str], str] = lambda text: text,
) -> list[str]:
  """Prompt fields for a passage's document metadata, in a fixed order.

  Publication date and version are always present (`desconocida` when
  unknown, never invented); the effective date and the source title only
  when known. `clean` neutralizes the free-text labels for the prompt
  they go into. Labels are clipped to their validated maximum length so a
  header stays bounded even for rows written outside the validators.
  """
  context = source or SourceContext()
  published = context.publication_date
  version = context.document_version
  meta = [
    f'publicado: {UNKNOWN_VALUE if published is None else published}',
    'versión: '
    + (
      UNKNOWN_VALUE
      if not version
      else clean(version[:DOCUMENT_VERSION_MAX_CHARS])
    ),
  ]
  if context.effective_date is not None:
    meta.append(f'vigente desde: {context.effective_date}')
  if context.source_title is not None:
    title = clean(context.source_title[:SOURCE_TITLE_MAX_CHARS])
    meta.append(f'fuente: «{title}»')
  return meta
