"""Documentary grounding: evidence retrieval and citation validation.

Before a documentary intervention the speak node retrieves local
passages for a bounded query (the debate question, the moderator's
message the turn answers and the latest intervention without citation
markers, tags or mentions, cut on a word boundary) and numbers them
`F1..Fn` in the order retrieval returns them. With the speaker's
`party_id` a share of the passages is reserved for that party's own
documents (`RetrievalService.search_for_party`): `F1..Fk` are the
own-party block (by score), then the global block (by score, any party,
duplicates removed). Without a party the search is global and the order
is the plain rank order.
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

Web search (Phase 6, only when the global capability and the debate's
`web_search_enabled` are both on, see `orchestration.runner`): local
retrieval always runs first. `search_external` then searches the web
only when the turn's local evidence is insufficient: fewer than
`WEB_SEARCH_MIN_LOCAL_PASSAGES` passages above the retrieval's minimum
score (an empty result or a failed retrieval included). It makes at most
one search per intervention (its `scope`, also bounded by the service's
per-intervention and per-debate limits), and the query is only the
moderator's directed question that the turn answers, else the
moderator's latest message to the speaker (or to every party) since its
last turn, else the current topic (the initial question or the
moderator's latest topic change), reformulated neutrally: mentions,
opinion-soliciting framing and loaded wording are dropped and official
data, studies and evaluations are asked for (`build_web_query`, no LLM
call), bounded to `MAX_WEB_QUERY_CHARS`: never conversation history nor
local document text. Equivalent queries of the debate are answered by the
service from its stored results (no new request), so several speakers
on one topic share one search. The results are numbered `W1..Wn` for
the turn; `validate_citations` then accepts only the `[Wn]` provided in
that turn (anything else is an invalid marker, like an unknown `[Fn]`)
and the valid ones become `Intervention.external_citations`. Any search
failure (timeout, provider error, budget or pricing refusal, limit
reached, disabled adapter) is logged (`search.skipped`) and the turn goes
on with its local evidence only: no source is ever fabricated. Without
the capability no search object exists and none of this runs.

The count can say "enough" while the passages are only on the topic and
do not answer the question; the speaker then says so ("nuestro programa
no lo detalla…", "no tenemos datos…"). `declares_missing_evidence`
detects that declaration (Spanish patterns, no LLM call; only own-party
or first-person admissions, never a rebuttal such as "el PP no
aborda…") while the turn streams;
a turn that made it without searching pauses its stream and searches
once (`force`): with sources the stream stops and the turn is generated
again with them, without sources the stream goes on (see
`orchestration.graph`).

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
from typing import Protocol

from agora.debate.models import EvidenceStatus, Intervention, InterventionKind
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
from agora.search.models import ExternalCitation, ExternalSource, SearchOutcome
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
# Web search debates also parse `[W1]` (and mixed groups `[F1, W2]`).
_WEB_MARKER_GROUP = re.compile(r'\[\s*([FW]\d+(?:\s*[,;]\s*[FW]\d+)*)\s*\]')
_WEB_MARKER = re.compile(r'([FW])(\d+)')

WEB_SEARCH_MIN_LOCAL_PASSAGES = 2
"""Local passages below which a turn of a web search debate searches."""
MAX_WEB_QUERY_CHARS = 300
# A speaker declaring its documents do not cover the question (Spanish).
_MISSING_EVIDENCE = re.compile(
  # «no consta», «no abordan», «no aportan estudios»…
  r'\bno\s+(?:consta|constan|figura|figuran|aparece|aparecen|recoge|'
  r'recogen|aborda|abordan|menciona|mencionan|trata|tratan|incluye|'
  r'incluyen|contempla|contemplan|especifica|especifican|detalla|'
  r'detallan|aporta|aportan|ofrece|ofrecen|contiene|contienen|cubre|'
  r'cubren|cita|citan|respalda|respaldan|documenta|documentan)\b'
  # «no hay / no tenemos / no contamos con / carecemos de … datos»
  r'|(?:\bno\s+(?:hay|tenemos|disponemos\s+de|contamos\s+con|existe|'
  r'existen|hemos\s+encontrado|encontramos|tengo|dispongo\s+de)|'
  r'\bcarecemos\s+de|\bcarezco\s+de)\s+'
  r'(?:\w+\s+){0,3}?(?:documentaci[oó]n|datos|informaci[oó]n|'
  r'documentos?|evidencias?|fuentes?|referencias?|estudios?|informes?|'
  r'cifras|pruebas)\b'
  # «sin datos», «falta documentación»
  r'|\b(?:sin|falta|faltan|falta\s+de)\s+(?:documentaci[oó]n|datos|'
  r'evidencias?|fuentes?|estudios?|informes?|cifras)\b',
  re.IGNORECASE,
)


_CLAUSE_ENDS = '.;!?\n'
# The clause speaks for the speaker or its party.
_OWN_VOICE = re.compile(
  r'\b(?:nosotros|nosotras|nuestro|nuestra|nuestros|nuestras|mi|mis)\b',
  re.IGNORECASE,
)
# The clause is about another party: a mention, an article before an
# acronym («el PP», «del PSOE»), «de <Nombre>», a possessive of another
# party («su programa», «vuestra propuesta») or a third person pronoun.
_OTHER_PARTY = re.compile(
  r'@\w'
  r'|\b(?i:el|la|los|las|del|de)\s+[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ-]*'
  r'|\b(?i:su|sus|vuestro|vuestra|vuestros|vuestras)\s+(?i:programa|'
  r'programas|documentos?|propuestas?|plan|planes|modelo|medidas?)\b'
  r'|\b(?i:ustedes|vosotros|ellos|ellas)\b'
)
# Retrieval query noise: citation and epistemic markers, bracketed tags
# and `@` mentions.
_QUERY_NOISE = re.compile(r'\[[^\]\n]{0,40}\]|(?<![\w@])@\w+')
_SPACE_BEFORE_PUNCT = re.compile(r'\s+([,.;:!?])')
_MENTION = re.compile(r'(?<![\w@])@\w+,?')
WEB_QUERY_SUFFIX = ': datos oficiales, estudios y evaluaciones'
# Opinion-soliciting framing at the start of a moderator message.
_OPINION_FRAMING = re.compile(
  r'^(?:'
  r'(?:quiero|quisiera|queremos|me\s+gustar[ií]a|nos\s+gustar[ií]a)\s+'
  r'(?:saber|conocer|escuchar|o[ií]r)\s+'
  r'|(?:(?:cu[aá]l|qu[eé])\s+es\s+)'
  r')?'
  r'(?:(?:vuestra|vuestras|su|sus|tu|tus)\s+'
  r'(?:opini[oó]n|opiniones|postura|posici[oó]n|valoraci[oó]n)\s+'
  r'(?:sobre|acerca\s+de|respecto\s+(?:a|de)|ante|de|en)\s+'
  r'|qu[eé]\s+(?:opin[aá]is|opinan|opinas|opina|pens[aá]is|piensan|'
  r'piensas|piensa|(?:os|les|te|le)\s+parece)\s+'
  r'(?:de|sobre|acerca\s+de|respecto\s+(?:a|de))?\s*'
  r'|(?:est[aá]is|est[aá]n|est[aá]s|est[aá])\s+a\s+favor\s+o\s+en\s+'
  r'contra\s+(?:de\s+)?'
  r')',
  re.IGNORECASE,
)
# Loaded wording that presumes a conclusion.
_LOADED: tuple[tuple[re.Pattern[str], str], ...] = (
  (
    re.compile(
      r'\s+(?:que|quienes?)\s+(?:avale|avalen|demuestre|demuestren|'
      r'respalde|respalden|confirme|confirmen|justifique|justifiquen|'
      r'refute|refuten|desmienta|desmientan)\b',
      re.IGNORECASE,
    ),
    ' sobre',
  ),
  (
    re.compile(
      r'\b(?:serios?|serias?|rigurosos?|rigurosas?|fiables?)\b\s*',
      re.IGNORECASE,
    ),
    '',
  ),
)


class WebSearch(Protocol):
  """The part of `ExternalSearchService` the speak node uses."""

  async def search(
    self,
    query: str,
    *,
    agent_id: str,
    scope: str,
    round_number: int = 0,
    intervention_id: str | None = None,
  ) -> SearchOutcome: ...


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
class ExternalPassage:
  """An external search result provided to one turn, under its per-turn
  marker (`W1`..)."""

  marker: str
  source: ExternalSource

  @property
  def label(self) -> str:
    return f'[{self.marker}]'


@dataclass(frozen=True)
class CitationOutcome:
  citations: tuple[Citation, ...]
  invalid_markers: tuple[str, ...]
  evidence_status: EvidenceStatus
  external_citations: tuple[ExternalCitation, ...] = ()


def build_retrieval_query(
  question: str,
  recent: Sequence[Intervention],
  *,
  moderator: str | None = None,
  max_chars: int = MAX_QUERY_CHARS,
) -> str:
  """The question, the moderator's message the turn answers (when it
  differs from the question) and the most recent intervention without
  citation markers, tags or mentions; at most `max_chars`, cut on a
  word boundary."""
  parts = [_query_text(question)]
  asked = _query_text(moderator or '')
  if asked and asked != parts[0]:
    parts.append(asked)
  if recent:
    parts.append(_query_text(_QUERY_NOISE.sub(' ', recent[-1].content)))
  return _cut_words('\n'.join(p for p in parts if p), max_chars)


def _query_text(text: str) -> str:
  """One line, single spaces, no space before punctuation."""
  return _SPACE_BEFORE_PUNCT.sub(r'\1', ' '.join(text.split()))


def _cut_words(text: str, limit: int) -> str:
  """`text` cut to `limit` characters on a word boundary (a single word
  longer than `limit` is cut hard)."""
  if len(text) <= limit:
    return text
  cut = text[: limit + 1]
  boundary = max(cut.rfind(' '), cut.rfind('\n'))
  if boundary <= 0:
    return text[:limit]
  return cut[:boundary].rstrip()


def number_passages(
  passages: Sequence[RetrievedPassage],
) -> tuple[EvidencePassage, ...]:
  """Markers `F1..Fn` in rank order."""
  return tuple(
    EvidencePassage(marker=f'F{n}', passage=p)
    for n, p in enumerate(passages, start=1)
  )


def number_external(
  sources: Sequence[ExternalSource],
) -> tuple[ExternalPassage, ...]:
  """Markers `W1..Wn` in the order the search returned the sources."""
  return tuple(
    ExternalPassage(marker=f'W{n}', source=s)
    for n, s in enumerate(sources, start=1)
  )


def validate_citations(
  text: str,
  evidence: Sequence[EvidencePassage],
  external: Sequence[ExternalPassage] | None = None,
) -> CitationOutcome:
  """Citations for the valid markers of `text`, in first-appearance
  order and without duplicates; unknown markers are returned verbatim.

  `external` is `None` without web search (only `[Fn]` are parsed, as
  before); otherwise the external sources of this turn (possibly none),
  and `[Wn]` markers are validated against them. Evidence is "cited"
  when any local or external marker is valid."""
  by_marker = {e.marker: e for e in evidence}
  by_web = {e.marker: e for e in external or ()}
  citations: list[Citation] = []
  web: list[ExternalCitation] = []
  cited: set[str] = set()
  invalid: list[str] = []
  for marker in _markers(text, web=external is not None):
    found = by_marker.get(marker)
    source = by_web.get(marker)
    if found is None and source is None:
      label = f'[{marker}]'
      if label not in invalid:
        invalid.append(label)
    elif marker not in cited:
      cited.add(marker)
      if found is not None:
        citations.append(
          _citation(found.passage).model_copy(update={'marker': marker})
        )
      elif source is not None:
        web.append(ExternalCitation.of(marker, source.source))
  if not evidence and not by_web:
    status = EvidenceStatus.NO_EVIDENCE
  elif citations or web:
    status = EvidenceStatus.SUPPORTED
  else:
    status = EvidenceStatus.UNSUPPORTED
  return CitationOutcome(tuple(citations), tuple(invalid), status, tuple(web))


def _markers(text: str, *, web: bool) -> list[str]:
  """Every cited marker of `text` (`F3`, and `W2` with web search), in
  order of appearance, normalized (`F03` is `F3`)."""
  if not web:
    return [
      f'F{int(number)}'
      for group in _MARKER_GROUP.finditer(text)
      for number in _MARKER.findall(group.group(1))
    ]
  return [
    f'{letter}{int(number)}'
    for group in _WEB_MARKER_GROUP.finditer(text)
    for letter, number in _WEB_MARKER.findall(group.group(1))
  ]


def needs_web_search(evidence: Sequence[EvidencePassage]) -> bool:
  """The selective search rule: local evidence is insufficient."""
  return len(evidence) < WEB_SEARCH_MIN_LOCAL_PASSAGES


def declares_missing_evidence(text: str) -> bool:
  """Whether a turn says its own documents do not cover the question.

  Only first-person or own-party admissions count: a matching phrase
  whose clause is about another party («el PP no aborda…», «su programa
  no detalla…», «según el PSOE, no hay datos…») or names one with an
  `@` mention after it is a rebuttal, not a gap, unless the clause also
  speaks for the speaker («nosotros», «nuestro programa»…)."""
  for match in _MISSING_EVIDENCE.finditer(text):
    start = max(text.rfind(c, 0, match.start()) for c in _CLAUSE_ENDS) + 1
    ends = [
      i for i in (text.find(c, match.end()) for c in _CLAUSE_ENDS) if i >= 0
    ]
    prefix = text[start : match.start()]
    suffix = text[match.end() : min(ends, default=len(text))]
    if _OWN_VOICE.search(prefix):
      return True
    if not _OTHER_PARTY.search(prefix) and '@' not in suffix:
      return True
  return False


def latest_moderator_prompt(
  transcript: Sequence[Intervention], speaker_id: str
) -> str | None:
  """The latest moderator message the speaker has not answered yet: sent
  after its last turn, to every party or to it. `None` without one."""
  for item in reversed(transcript):
    if item.speaker_id == speaker_id:
      return None
    if item.kind is InterventionKind.MODERATOR and (
      not item.addressed_to or speaker_id in item.addressed_to
    ):
      return item.content
  return None


def build_web_query(
  topic: str, directed: str | None, moderator: str | None = None
) -> str:
  """A neutral, evidence-seeking query about what the turn answers: the
  directed question, else the moderator's latest message to the
  speaker, else the current topic. Mentions, opinion-soliciting framing
  («vuestra opinión sobre», «qué pensáis de»…) and loaded wording
  («serio», «que avale»…) are dropped and the subject is asked for
  official data, studies and evaluations (deterministic, no LLM call);
  bounded, never history nor document text."""
  text = (directed or '').strip() or (moderator or '').strip() or topic.strip()
  subject = _neutral_subject(text) or _neutral_subject(topic) or text
  room = MAX_WEB_QUERY_CHARS - len(WEB_QUERY_SUFFIX)
  return _cut_words(' '.join(subject.split()), room) + WEB_QUERY_SUFFIX


def _neutral_subject(text: str) -> str:
  """`text` without mentions, opinion framing, loaded wording and
  question or closing punctuation."""
  plain = ' '.join(_MENTION.sub(' ', text).split())
  plain = plain.strip(' ¿?¡!.,;:')
  for pattern, replacement in _LOADED:
    plain = pattern.sub(replacement, plain)
  plain = _OPINION_FRAMING.sub('', plain, count=1)
  return ' '.join(plain.split()).strip(' ¿?¡!.,;:')


async def search_external(
  search: WebSearch | None,
  evidence: Sequence[EvidencePassage],
  query: str,
  *,
  debate_id: str,
  agent_id: str,
  round_number: int,
  intervention_id: str,
  force: bool = False,
) -> tuple[ExternalPassage, ...] | None:
  """The turn's external sources: `None` without web search (no search
  object), empty when local evidence suffices (unless `force`) or the
  search failed."""
  if search is None:
    return None
  if not force and not needs_web_search(evidence):
    return ()
  try:
    outcome = await search.search(
      query,
      agent_id=agent_id,
      scope=intervention_id,
      round_number=round_number,
      intervention_id=intervention_id,
    )
  except Exception as error:
    # Never blocks the turn: local evidence only, nothing fabricated.
    code = getattr(error, 'code', None) or getattr(error, 'reason', None)
    logger.warning(
      'Debate %s: web search skipped for %s (%s); local evidence only',
      debate_id,
      intervention_id,
      code or type(error).__name__,
      extra={
        'event': 'search.skipped',
        'debate_id': debate_id,
        'agent_id': agent_id,
        'intervention_id': intervention_id,
        'error': code or type(error).__name__,
      },
    )
    return ()
  return number_external(outcome.sources)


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
