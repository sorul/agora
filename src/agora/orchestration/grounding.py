"""Documentary grounding: evidence retrieval and citation validation.

Before a documentary intervention the speak node retrieves local passages
for a bounded query (the debate question plus the latest intervention)
and numbers them `F1..Fn` in the order retrieval returns them. With the
speaker's `party_id` a share of the passages is reserved for that
party's own documents (`RetrievalService.search_for_party`): `F1..Fk`
are the own-party block (by score), then the global block (by score,
any party, duplicates removed). Without a party the search is global
and the order is the plain rank order.
After streaming, `validate_citations` parses the `[Fn]` markers of the
generated text (also grouped as `[F1, F3]` or chained as `[F1][F2]`) and
keeps only those that match a passage retrieved for that same turn;
anything else is recorded verbatim as an invalid marker. The text itself
is never rewritten.

Retrieval failures (an unavailable knowledge runtime or any search
error) are logged and treated as "no evidence": the debate goes on and no
other source is ever consulted. Each successful search is logged in
`retrieval_logs` with a hash of the query, never its text.

Every search (failed ones included) also emits the structured log event
`rag.retrieval` and, with a `TraceRecorder`, a compact `retrieval` trace
event: duration, passages returned, top / lowest returned score
(rounded), the party filter and quota, document ids, whether the run's
`RetrievalCache` answered it and, for an empty result, why
(`no_index`, `no_documents`, `below_min_score`, `filtered_out`). Neither
ever carries the query or any passage text.

Each passage carries its document's temporal metadata (`SourceContext`),
joined from SQLite by `document_id` with one `list_documents` query per
turn (Qdrant payloads are never used for it). A missing row or a failed
lookup leaves the metadata unknown; the evidence itself is kept.
"""

import hashlib
import logging
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace

from agora.debate.models import EvidenceStatus, Intervention
from agora.knowledge.cache import RetrievalCache
from agora.knowledge.metadata import source_context
from agora.knowledge.models import (
  Citation,
  RetrievalLogEntry,
  RetrievedPassage,
  SourceContext,
  citation_excerpt,
)
from agora.knowledge.ports import RetrievalLogRepository
from agora.knowledge.retrieval import RetrievalReport, RetrievalService
from agora.observability.context import bind_log_context
from agora.observability.trace import TraceRecorder
from agora.verification.ports import DocumentLookup

logger = logging.getLogger(__name__)

RetrievalProvider = Callable[[], Awaitable[RetrievalService]]
"""Returns the retrieval service; may raise `KnowledgeUnavailableError`."""

MAX_QUERY_CHARS = 1000
EMPTY_NO_INDEX = 'no_index'
DIAGNOSTIC_DOCUMENT_IDS = 20

# `[F1]`, `[F1, F3]`, `[F1; F2]`; chained markers match one by one.
_MARKER_GROUP = re.compile(r'\[\s*(F\d+(?:\s*[,;]\s*F\d+)*)\s*\]')
_MARKER = re.compile(r'F(\d+)')


@dataclass(frozen=True)
class EvidencePassage:
  """A passage retrieved for one turn, under its per-turn marker, with
  its document's metadata (`None`: unknown)."""

  marker: str
  passage: RetrievedPassage
  source: SourceContext | None = None

  @property
  def label(self) -> str:
    return f'[{self.marker}]'


@dataclass(frozen=True)
class CitationOutcome:
  citations: tuple[Citation, ...]
  invalid_markers: tuple[str, ...]
  evidence_status: EvidenceStatus


def build_retrieval_query(
  question: str,
  recent: Sequence[Intervention],
  *,
  max_chars: int = MAX_QUERY_CHARS,
) -> str:
  """The question plus the most recent intervention, at most `max_chars`."""
  parts = [question.strip()]
  if recent:
    parts.append(recent[-1].content.strip())
  return '\n'.join(p for p in parts if p)[:max_chars]


def number_passages(
  passages: Sequence[RetrievedPassage],
) -> tuple[EvidencePassage, ...]:
  """Markers `F1..Fn` in rank order."""
  return tuple(
    EvidencePassage(marker=f'F{n}', passage=p)
    for n, p in enumerate(passages, start=1)
  )


def validate_citations(
  text: str, evidence: Sequence[EvidencePassage]
) -> CitationOutcome:
  """Citations for the valid markers of `text`, in first-appearance
  order and without duplicates; unknown markers are returned verbatim."""
  by_marker = {e.marker: e for e in evidence}
  citations: list[Citation] = []
  cited: set[str] = set()
  invalid: list[str] = []
  for group in _MARKER_GROUP.finditer(text):
    for number in _MARKER.findall(group.group(1)):
      marker = f'F{int(number)}'
      found = by_marker.get(marker)
      if found is None:
        label = f'[{marker}]'
        if label not in invalid:
          invalid.append(label)
      elif marker not in cited:
        cited.add(marker)
        citations.append(_citation(found.passage))
  if not evidence:
    status = EvidenceStatus.NO_EVIDENCE
  elif citations:
    status = EvidenceStatus.SUPPORTED
  else:
    status = EvidenceStatus.UNSUPPORTED
  return CitationOutcome(tuple(citations), tuple(invalid), status)


async def retrieve_evidence(
  provider: RetrievalProvider | None,
  query: str,
  *,
  debate_id: str,
  round_number: int,
  agent_id: str,
  logs: RetrievalLogRepository | None,
  documents: DocumentLookup | None = None,
  party_id: str | None = None,
  cache: RetrievalCache | None = None,
  trace: TraceRecorder | None = None,
) -> tuple[EvidencePassage, ...]:
  """Passages for this turn, with their document metadata when
  `documents` is given; empty on any retrieval failure. `party_id`
  reserves a share of them for that party's documents; `cache` answers
  repeated queries of the run (identical passages)."""
  diagnostics = _Diagnostics(
    debate_id, round_number, agent_id, party_id, query, trace
  )
  if provider is None:
    logger.warning('Debate %s: no retrieval service configured', debate_id)
    await diagnostics.emit(None, error='not_configured')
    return ()
  try:
    service = await provider()
    if party_id is not None and isinstance(service, RetrievalService):
      diagnostics.quota = service.own_limit
    report = await _search(service, query, party_id, cache)
  except Exception as error:
    logger.warning(
      'Debate %s: retrieval unavailable (%s); continuing without evidence',
      debate_id,
      type(error).__name__,
    )
    await diagnostics.emit(None, error=type(error).__name__)
    return ()
  await diagnostics.emit(report)
  evidence = number_passages(report.result.passages)
  if logs is not None:
    await _log(logs, report, query, debate_id, round_number, agent_id)
  return await attach_sources(evidence, documents, debate_id=debate_id)


async def _search(
  service: RetrievalService,
  query: str,
  party_id: str | None,
  cache: RetrievalCache | None,
) -> RetrievalReport:
  # Every agent may consult every party's documents; the speaker's own
  # party only gets a reserved share, never an exclusive filter. Only the
  # real service is cached (it carries the corpus version).
  if cache is None or not isinstance(service, RetrievalService):
    if party_id is None:
      return await service.search(query)
    return await service.search_for_party(query, party_id)
  if party_id is None:
    return await cache.search(service, query)
  return await cache.search_for_party(service, query, party_id)


class _Diagnostics:
  """`rag.retrieval` log and `retrieval` trace of one search."""

  def __init__(
    self,
    debate_id: str,
    round_number: int,
    agent_id: str,
    party_id: str | None,
    query: str,
    trace: TraceRecorder | None,
  ) -> None:
    self._debate_id = debate_id
    self._round = round_number
    self._agent_id = agent_id
    self._party_id = party_id
    self._query_length = len(query)
    self._trace = trace
    self._started = time.perf_counter()
    self.quota = 0

  async def emit(
    self, report: RetrievalReport | None, *, error: str | None = None
  ) -> None:
    payload = self.payload(report, error=error)
    with bind_log_context(round_id=self._round, agent_id=self._agent_id):
      logger.info(
        'Retrieval: %d passages (%s)',
        payload['passages'],
        payload['empty_reason'] or 'ok',
        extra={
          'event': 'rag.retrieval',
          'debate_id': self._debate_id,
          **payload,
        },
      )
    if self._trace is not None:
      await self._trace.record(
        self._debate_id,
        'retrieval',
        round_number=self._round,
        agent_id=self._agent_id,
        payload=payload,
      )

  def payload(
    self, report: RetrievalReport | None, *, error: str | None = None
  ) -> dict[str, object]:
    """Compact diagnostics: no query, no passage text."""
    passages = () if report is None else report.result.passages
    scores = [p.score for p in passages]
    documents = list(dict.fromkeys(p.chunk.document_id for p in passages))
    elapsed = (time.perf_counter() - self._started) * 1000
    return {
      # Wall time of the whole lookup (service, embedding, cache).
      'duration_ms': round(elapsed, 1),
      'query_length': self._query_length,
      'passages': len(passages),
      'candidates': 0 if report is None else report.candidate_count,
      'top_score': _rounded(None if report is None else report.top_score),
      'min_score': _rounded(min(scores, default=None)),
      'party_filter': self._party_id,
      'party_quota': self.quota,
      'document_ids': documents[:DIAGNOSTIC_DOCUMENT_IDS],
      'cache_hit': False if report is None else report.cache_hit,
      'empty_reason': (
        EMPTY_NO_INDEX if report is None else report.empty_reason
      ),
      'error': error,
    }


def _rounded(score: float | None) -> float | None:
  return None if score is None else round(score, 3)


async def attach_sources(
  evidence: tuple[EvidencePassage, ...],
  documents: DocumentLookup | None,
  *,
  debate_id: str,
) -> tuple[EvidencePassage, ...]:
  """`evidence` with each passage's document metadata, from one
  `list_documents` query; unknown for missing rows or a failed lookup."""
  if documents is None or not evidence:
    return evidence
  try:
    corpus = await documents.list_documents()
  except Exception as error:
    logger.warning(
      'Debate %s: document metadata unavailable (%s); dates unknown',
      debate_id,
      type(error).__name__,
    )
    return evidence
  by_id = {d.id: d for d in corpus}
  attached: list[EvidencePassage] = []
  for item in evidence:
    document = by_id.get(item.passage.chunk.document_id)
    source = None if document is None else source_context(document, corpus)
    attached.append(replace(item, source=source))
  return tuple(attached)


async def _log(
  logs: RetrievalLogRepository,
  report: RetrievalReport,
  query: str,
  debate_id: str,
  round_number: int,
  agent_id: str,
) -> None:
  entry = RetrievalLogEntry(
    debate_id=debate_id,
    round_number=round_number,
    agent_id=agent_id,
    query_sha256=hashlib.sha256(query.encode()).hexdigest(),
    query_length=len(query),
    result_count=len(report.result.passages),
    top_score=report.top_score,
    chunk_ids=tuple(p.chunk.chunk_id for p in report.result.passages),
    latency_ms=max(0.0, report.latency_ms),
  )
  try:
    await logs.append(entry)
  except Exception as error:
    # Diagnostics must never stop a debate.
    logger.warning(
      'Debate %s: could not store retrieval diagnostics (%s)',
      debate_id,
      type(error).__name__,
    )


def _citation(passage: RetrievedPassage) -> Citation:
  chunk = passage.chunk
  return Citation(
    document_id=chunk.document_id,
    chunk_id=chunk.chunk_id,
    filename=passage.filename,
    page=chunk.page,
    section=chunk.section,
    excerpt=citation_excerpt(chunk.text),
  )
