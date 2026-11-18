"""Documentary grounding: evidence retrieval and citation validation.

Before a documentary intervention the speak node retrieves local passages
for a bounded query (the debate question plus the latest intervention),
across every party's documents, and numbers them `F1..Fn` in rank order.
After streaming, `validate_citations` parses the `[Fn]` markers of the
generated text (also grouped as `[F1, F3]` or chained as `[F1][F2]`) and
keeps only those that match a passage retrieved for that same turn;
anything else is recorded verbatim as an invalid marker. The text itself
is never rewritten.

Retrieval failures (an unavailable knowledge runtime or any search
error) are logged and treated as "no evidence": the debate goes on and no
other source is ever consulted. Each successful search is logged in
`retrieval_logs` with a hash of the query, never its text.
"""

import hashlib
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from agora.debate.models import EvidenceStatus, Intervention
from agora.knowledge.models import (
  Citation,
  RetrievalLogEntry,
  RetrievedPassage,
  citation_excerpt,
)
from agora.knowledge.ports import RetrievalLogRepository
from agora.knowledge.retrieval import RetrievalReport, RetrievalService

logger = logging.getLogger(__name__)

RetrievalProvider = Callable[[], Awaitable[RetrievalService]]
"""Returns the retrieval service; may raise `KnowledgeUnavailableError`."""

MAX_QUERY_CHARS = 1000

# `[F1]`, `[F1, F3]`, `[F1; F2]`; chained markers match one by one.
_MARKER_GROUP = re.compile(r'\[\s*(F\d+(?:\s*[,;]\s*F\d+)*)\s*\]')
_MARKER = re.compile(r'F(\d+)')


@dataclass(frozen=True)
class EvidencePassage:
  """A passage retrieved for one turn, under its per-turn marker."""

  marker: str
  passage: RetrievedPassage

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
) -> tuple[EvidencePassage, ...]:
  """Passages for this turn; empty on any retrieval failure."""
  if provider is None:
    logger.warning('Debate %s: no retrieval service configured', debate_id)
    return ()
  try:
    service = await provider()
    # No party filter: every agent may consult every party's documents.
    report = await service.search(query)
  except Exception as error:
    logger.warning(
      'Debate %s: retrieval unavailable (%s); continuing without evidence',
      debate_id,
      type(error).__name__,
    )
    return ()
  evidence = number_passages(report.result.passages)
  if logs is not None:
    await _log(logs, report, query, debate_id, round_number, agent_id)
  return evidence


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
