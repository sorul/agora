"""Knowledge domain models: documents, chunks, retrieval and citations."""

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import (
  AfterValidator,
  BaseModel,
  BeforeValidator,
  ConfigDict,
  Field,
  model_validator,
)

from agora.shared.types import NonEmptyStr, UtcDatetime, utc_now

PageNumber = Annotated[int, Field(ge=1)]
NonNegativeInt = Annotated[int, Field(ge=0)]

CITATION_EXCERPT_MAX_CHARS = 300
"""Upper bound of a citation excerpt; callers shorten passages to fit."""


def citation_excerpt(text: str, limit: int = CITATION_EXCERPT_MAX_CHARS) -> str:
  """`text` with collapsed whitespace, cut at a word boundary to fit
  `limit` characters (an ellipsis marks the cut)."""
  collapsed = ' '.join(text.split())
  if len(collapsed) <= limit:
    return collapsed
  cut = collapsed[: limit - 1]
  space = cut.rfind(' ')
  if space > 0:
    cut = cut[:space]
  return cut.rstrip() + '…'


DocumentOrigin = Literal['upload', 'web']
"""`upload`: the user uploaded the file; `web`: an external source the
user explicitly promoted to the local corpus (only its stored excerpt)."""

SourceType = Literal['party_program', 'reference']
"""`party_program` holds a party's declared positions; `reference` holds
neutral background material."""


class DocumentFormat(StrEnum):
  PDF = 'pdf'
  TXT = 'txt'
  MARKDOWN = 'markdown'
  DOCX = 'docx'


class DocumentStatus(StrEnum):
  PENDING = 'pending'
  INDEXED = 'indexed'
  FAILED = 'failed'
  # Indexed in an embedding space that is no longer the active one.
  STALE = 'stale'


class IngestionErrorCode(StrEnum):
  """Stable reasons an ingestion failed, persisted with the document."""

  EMPTY = 'empty'
  CORRUPTED = 'corrupted'
  UNSUPPORTED = 'unsupported'
  SCANNED = 'scanned'
  TOO_LARGE = 'too_large'
  EMBEDDING_FAILED = 'embedding_failed'
  INDEX_FAILED = 'index_failed'


def document_id_for(filename: str, party_id: str | None) -> str:
  """Stable id: the same filename and party always map to one document."""
  key = f'{filename.casefold()}|{party_id or ""}'
  return 'doc-' + hashlib.sha256(key.encode()).hexdigest()[:16]


def chunk_id_for(document_id: str, index: int) -> str:
  """Stable id of the `index`-th chunk of a document."""
  return f'{document_id}:{index:04d}'


def content_hash(data: bytes) -> str:
  """Hex sha256 of the raw document bytes."""
  return hashlib.sha256(data).hexdigest()


DOCUMENT_VERSION_MAX_CHARS = 60
SOURCE_TITLE_MAX_CHARS = 200

INVALID_DATE = 'Fecha no válida: usa el formato AAAA-MM-DD con una fecha real.'
NOT_TEXT = 'Debe ser un texto.'
VERSION_TOO_LONG = (
  f'La versión admite como máximo {DOCUMENT_VERSION_MAX_CHARS} caracteres.'
)
TITLE_TOO_LONG = (
  'El título de la fuente admite como máximo '
  f'{SOURCE_TITLE_MAX_CHARS} caracteres.'
)

_ISO_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def parse_iso_date(value: object) -> date | None:
  """A real calendar date from `YYYY-MM-DD` (or a `date`); blank is
  `None`. Raises `ValueError` with a Spanish message otherwise."""
  if value is None:
    return None
  if isinstance(value, date) and not isinstance(value, datetime):
    return value
  if isinstance(value, str):
    text = value.strip()
    if not text:
      return None
    if _ISO_DATE.match(text):
      try:
        return date.fromisoformat(text)
      except ValueError:
        pass
  raise ValueError(INVALID_DATE)


def clean_label(value: object, *, limit: int, too_long: str) -> str | None:
  """Printable text with collapsed whitespace; blank is `None`."""
  if value is None:
    return None
  if not isinstance(value, str):
    raise ValueError(NOT_TEXT)
  printable = ''.join(ch if ch.isprintable() else ' ' for ch in value)
  text = ' '.join(printable.split())
  if not text:
    return None
  if len(text) > limit:
    raise ValueError(too_long)
  return text


def clean_version(value: object) -> str | None:
  return clean_label(
    value, limit=DOCUMENT_VERSION_MAX_CHARS, too_long=VERSION_TOO_LONG
  )


def clean_title(value: object) -> str | None:
  return clean_label(
    value, limit=SOURCE_TITLE_MAX_CHARS, too_long=TITLE_TOO_LONG
  )


def source_key_for(source_title: str | None) -> str | None:
  """Case-folded title that groups the versions of one source."""
  if source_title is None:
    return None
  key = ' '.join(source_title.split()).casefold()
  return key or None


OptionalDate = Annotated[date | None, BeforeValidator(parse_iso_date)]
OptionalVersion = Annotated[str | None, AfterValidator(clean_version)]
OptionalTitle = Annotated[str | None, AfterValidator(clean_title)]


@dataclass(frozen=True)
class SourceContext:
  """Temporal metadata of a passage's document, joined from SQLite by
  `document_id` where passages are rendered (speaker evidence block) or
  verified. `None` fields are unknown and never inferred.
  `has_versions`: other documents of the corpus are versions of the same
  source."""

  publication_date: date | None = None
  effective_date: date | None = None
  document_version: str | None = None
  source_title: str | None = None
  source_key: str | None = None
  party_id: str | None = None
  has_versions: bool = False


class Document(BaseModel):
  """An ingested source document; the SQLite row is the source of truth.

  `publication_date`, `effective_date` (laws: in force from),
  `document_version` and `source_title` are optional metadata provided by
  the user; `None` means unknown and is never inferred from the file.
  Documents with the same `source_key` (case-folded `source_title`) and
  party are versions of one source. Metadata edits set
  `metadata_updated_at` and never change the id, chunks or vectors.
  """

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  filename: NonEmptyStr
  party_id: NonEmptyStr | None = None
  source_type: SourceType
  format: DocumentFormat
  content_hash: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
  status: DocumentStatus
  error_code: IngestionErrorCode | None = None
  error_message: str | None = None
  page_count: NonNegativeInt | None = None
  chunk_count: NonNegativeInt = 0
  embedding_space: NonEmptyStr | None = None
  ingested_at: UtcDatetime
  updated_at: UtcDatetime
  publication_date: OptionalDate = None
  effective_date: OptionalDate = None
  document_version: OptionalVersion = None
  source_title: OptionalTitle = None
  metadata_updated_at: UtcDatetime | None = None
  origin: DocumentOrigin = 'upload'
  origin_url: str | None = None
  origin_ref: str | None = None

  @property
  def source_key(self) -> str | None:
    return source_key_for(self.source_title)


class ExtractedSegment(BaseModel):
  """A contiguous piece of text from one page or section; chunks never span
  two segments."""

  model_config = ConfigDict(frozen=True)

  text: NonEmptyStr
  page: PageNumber | None = None
  section: str | None = None


class ExtractedDocument(BaseModel):
  """Normalized text of a document, split into ordered segments."""

  model_config = ConfigDict(frozen=True)

  format: DocumentFormat
  segments: Annotated[tuple[ExtractedSegment, ...], Field(min_length=1)]
  page_count: NonNegativeInt | None = None


class Chunk(BaseModel):
  """A retrievable passage of a document."""

  model_config = ConfigDict(frozen=True)

  chunk_id: NonEmptyStr
  document_id: NonEmptyStr
  index: NonNegativeInt
  text: NonEmptyStr
  page: PageNumber | None = None
  section: str | None = None


class RetrievedPassage(BaseModel):
  """A chunk returned by a search, with its document metadata and score."""

  model_config = ConfigDict(frozen=True)

  chunk: Chunk
  score: float
  filename: NonEmptyStr
  party_id: str | None = None
  source_type: SourceType


class RetrievalFilters(BaseModel):
  """Restricts a search; `None` means no restriction on that field."""

  model_config = ConfigDict(frozen=True)

  party_ids: tuple[NonEmptyStr, ...] | None = None
  document_ids: tuple[NonEmptyStr, ...] | None = None
  source_types: tuple[SourceType, ...] | None = None


class RetrievalResult(BaseModel):
  """Passages for one query; `empty` is explicit so callers cannot confuse
  "no evidence" with a failure."""

  model_config = ConfigDict(frozen=True)

  passages: tuple[RetrievedPassage, ...] = ()
  empty: bool = True

  @model_validator(mode='before')
  @classmethod
  def _derive_empty(cls, data: Any) -> Any:
    if isinstance(data, dict) and 'empty' not in data:
      return {**data, 'empty': not data.get('passages')}
    return data

  @model_validator(mode='after')
  def _check_empty(self) -> Self:
    if self.empty != (not self.passages):
      raise ValueError('empty must be true exactly when there are no passages')
    return self


class Citation(BaseModel):
  """A validated reference from an intervention to a retrieved chunk.

  `marker` is the `F<n>` marker the turn used for it (`None` for
  citations stored before migration 30; see
  `agora.api.schemas.CitationOut`)."""

  model_config = ConfigDict(frozen=True)

  document_id: NonEmptyStr
  chunk_id: NonEmptyStr
  filename: NonEmptyStr
  page: PageNumber | None = None
  section: str | None = None
  excerpt: Annotated[str, Field(max_length=CITATION_EXCERPT_MAX_CHARS)]
  marker: str | None = None


class RetrievalLogEntry(BaseModel):
  """Diagnostics of one retrieval; holds no query or passage text."""

  model_config = ConfigDict(frozen=True)

  debate_id: NonEmptyStr
  round_number: Annotated[int, Field(ge=1)]
  agent_id: NonEmptyStr
  query_sha256: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
  query_length: NonNegativeInt
  result_count: NonNegativeInt
  top_score: float | None = None
  chunk_ids: tuple[NonEmptyStr, ...] = ()
  latency_ms: Annotated[float, Field(ge=0)]
  created_at: UtcDatetime = Field(default_factory=utc_now)
