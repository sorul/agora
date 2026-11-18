"""Knowledge domain models: documents, chunks, retrieval and citations."""

import hashlib
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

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


class Document(BaseModel):
  """An ingested source document; the SQLite row is the source of truth."""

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
  """A validated reference from an intervention to a retrieved chunk."""

  model_config = ConfigDict(frozen=True)

  document_id: NonEmptyStr
  chunk_id: NonEmptyStr
  filename: NonEmptyStr
  page: PageNumber | None = None
  section: str | None = None
  excerpt: Annotated[str, Field(max_length=CITATION_EXCERPT_MAX_CHARS)]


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
