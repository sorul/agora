"""Fixtures for the fact checker: SQLite storage, a keyword corpus behind
a real `RetrievalService` and helpers to script verifier replies."""

import json
import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite
import pytest
from tests.persistence.conftest import (
  make_party,
  make_spokesperson,
  seed_parties,
)

from agora.debate.models import Debate, Intervention, InterventionKind
from agora.knowledge.models import (
  Chunk,
  Document,
  DocumentFormat,
  DocumentStatus,
  RetrievalFilters,
  RetrievedPassage,
  SourceType,
)
from agora.knowledge.retrieval import RetrievalService
from agora.llm.fake import FakeLLM
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.personas.models import Participant
from agora.verification.service import FactChecker

T0 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
SPACE = 'fake-space'
DEBATE = 'debate-1'
_WORD = re.compile(r'\w{4,}')


def words(text: str) -> set[str]:
  return set(_WORD.findall(text.casefold()))


@dataclass
class Corpus:
  """Passages scored by word overlap with the query (no real vectors)."""

  passages: list[RetrievedPassage] = field(default_factory=list)
  documents: dict[str, Document] = field(default_factory=dict)
  last_query: str = ''
  fail: bool = False
  searches: list[RetrievalFilters | None] = field(default_factory=list)

  def add(
    self,
    document_id: str,
    text: str,
    *,
    party_id: str | None,
    source_type: SourceType = 'party_program',
    index: int = 0,
    register: bool = True,
  ) -> None:
    chunk = Chunk(
      chunk_id=f'{document_id}:{index:04d}',
      document_id=document_id,
      index=index,
      text=text,
    )
    self.passages.append(
      RetrievedPassage(
        chunk=chunk,
        score=0.0,
        filename=f'{document_id}.txt',
        party_id=party_id,
        source_type=source_type,
      )
    )
    if register:
      self.documents[document_id] = Document(
        id=document_id,
        filename=f'{document_id}.txt',
        party_id=party_id,
        source_type=source_type,
        format=DocumentFormat.TXT,
        content_hash=f'{len(self.documents):064x}',
        status=DocumentStatus.INDEXED,
        embedding_space=SPACE,
        ingested_at=T0,
        updated_at=T0,
      )

  # Embedder protocol.
  @property
  def space_id(self) -> str:
    return SPACE

  @property
  def dimension(self) -> int:
    return 1

  def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
    return [[0.0] for _ in texts]

  def embed_query(self, text: str) -> list[float]:
    self.last_query = text
    return [0.0]

  # VectorIndex protocol (only `search` matters here).
  def search(
    self,
    vector: Sequence[float],
    *,
    limit: int,
    filters: RetrievalFilters | None = None,
  ) -> list[RetrievedPassage]:
    self.searches.append(filters)
    if self.fail:
      raise RuntimeError('index down')
    query = words(self.last_query)
    scored = []
    for passage in self.passages:
      parties = filters.party_ids if filters else None
      if parties is not None and passage.party_id not in parties:
        continue
      documents = filters.document_ids if filters else None
      if documents is not None and passage.chunk.document_id not in documents:
        continue
      overlap = len(query & words(passage.chunk.text))
      if overlap:
        scored.append(passage.model_copy(update={'score': float(overlap)}))
    scored.sort(key=lambda p: p.score, reverse=True)
    return scored[:limit]

  def upsert(self, *args: object) -> None:  # pragma: no cover
    raise NotImplementedError

  def delete_document(self, document_id: str) -> None:  # pragma: no cover
    raise NotImplementedError

  def get_chunk(self, chunk_id: str) -> Chunk | None:
    for passage in self.passages:
      if passage.chunk.chunk_id == chunk_id:
        return passage.chunk
    return None

  async def chunk_lookup(self, chunk_id: str) -> Chunk | None:
    """`ChunkLookup.get_chunk` (async), see `ChunkStore`."""
    return self.get_chunk(chunk_id)

  def count(self, document_id: str | None = None) -> int:  # pragma: no cover
    return len(self.passages)

  # DocumentLookup protocol.
  async def get(self, document_id: str) -> Document | None:
    return self.documents.get(document_id)

  async def list_documents(self) -> list[Document]:
    return list(self.documents.values())

  def service(self) -> RetrievalService:
    return RetrievalService(
      self, self, top_k=6, min_score=0.5, max_context_chars=10_000
    )

  async def provider(self) -> RetrievalService:
    return self.service()


@dataclass
class ChunkStore:
  """The fact-checker's `ChunkLookup` over a `Corpus`."""

  corpus: Corpus
  calls: list[str] = field(default_factory=list)

  async def get_chunk(self, chunk_id: str) -> Chunk | None:
    self.calls.append(chunk_id)
    return await self.corpus.chunk_lookup(chunk_id)


PARTICIPANTS = (
  Participant(
    party=make_party('pfn', 'PFN'), spokesperson=make_spokesperson('pfn')
  ),
  Participant(
    party=make_party('ufs', 'UFS'), spokesperson=make_spokesperson('ufs')
  ),
)


def intervention(
  intervention_id: str,
  speaker: str,
  content: str,
  *,
  sequence: int,
  round_number: int = 1,
  kind: InterventionKind = InterventionKind.OPENING,
) -> Intervention:
  return Intervention(
    id=intervention_id,
    debate_id=DEBATE,
    round_number=round_number,
    sequence=sequence,
    speaker_id=speaker,
    kind=kind,
    content=content,
    created_at=T0,
  )


@dataclass
class Env:
  conn: aiosqlite.Connection
  repo: SqliteVerificationRepository
  debates: SqliteDebateRepository
  corpus: Corpus

  async def store(self, *items: Intervention) -> list[Intervention]:
    for item in items:
      await self.debates.append_intervention(item)
    return list(items)

  def checker(self, llm: FakeLLM, **overrides: object) -> FactChecker:
    options: dict[str, object] = {
      'retrieval': self.corpus.provider,
      'model': 'fake/fact-check',
    }
    options.update(overrides)
    return FactChecker(llm, self.repo, self.corpus, **options)  # type: ignore[arg-type]


@pytest.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
  conn = await open_database(tmp_path / 'agora.db')
  await apply_migrations(conn)
  await seed_parties(conn, ('pfn', 'PFN'), ('ufs', 'UFS'))
  debates = SqliteDebateRepository(conn)
  await debates.add(Debate(id=DEBATE, topic='Empleo', party_ids=('pfn', 'ufs')))
  try:
    yield Env(conn, SqliteVerificationRepository(conn), debates, Corpus())
  finally:
    await conn.close()


def extraction(*claims: dict[str, object]) -> str:
  return json.dumps({'claims': list(claims)}, ensure_ascii=False)


def claim(
  intervention_id: str,
  quote: str,
  kind: str = 'factual',
  *,
  text: str | None = None,
  target: str | None = None,
) -> dict[str, object]:
  return {
    'intervention_id': intervention_id,
    'quote': quote,
    'text': text or quote,
    'kind': kind,
    'target_party_id': target,
  }


def verdicts(*items: dict[str, object]) -> str:
  return json.dumps({'verdicts': list(items)}, ensure_ascii=False)


def verdict(
  ref: str,
  status: str,
  *evidence: tuple[str, str],
  uncertainty: str = 'low',
  explanation: str = 'Explicación neutral.',
) -> dict[str, object]:
  return {
    'claim_ref': ref,
    'status': status,
    'explanation': explanation,
    'uncertainty': uncertainty,
    'evidence': [{'marker': m, 'relation': r} for m, r in evidence],
  }
