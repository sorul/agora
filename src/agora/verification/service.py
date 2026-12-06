"""Evidence-based fact-checking of one debate round.

Pipeline (`FactChecker.verify_round`):

1. One batched extraction call for the round's party interventions
   (none when the round has no intervention). Claims whose `quote` is not
   an exact substring of their intervention are dropped, identical
   normalized claims of one intervention are deduplicated and at most
   `max_claims_per_intervention` / `max_claims_per_round` are kept.
2. Predictions, opinions and rhetoric get `not_verifiable`
   deterministically.
3. Local retrieval per verifiable claim (party positions query the
   target party's documents first, then the whole corpus), bounded in
   passages and characters. A retrieval failure means no evidence.
4. Claims without usable evidence get `insufficient_evidence`
   deterministically (no call); the others are looked up in the cache.
5. One batched verification call for the cache misses, with passages
   numbered `E1..En` per claim.
6. Deterministic post-validation: unknown markers are dropped, a
   party-position verdict only counts evidence from the target party's
   documents, `supported`/`contradicted` without matching evidence become
   `insufficient_evidence`, and conflicting evidence is never resolved in
   favor of either side (`insufficient_evidence`, high uncertainty).
7. Temporal rules over the documents' SQLite metadata: conflicting
   evidence from different versions or dates of one source or party is
   flagged `temporal_conflict` (`insufficient_evidence`, high
   uncertainty); a verdict resting only on undated documents is flagged
   `undated_source` and one resting on a source with other versions
   `multiple_versions` (both: uncertainty at least `medium`). Dates alone
   never decide a verdict and an older version is never deemed false.

The extraction reply is cached (`ExtractionCache`, keyed by a hash of
the exact prompt, the extraction model and `PROMPT_VERSION`): a retried
or resumed attempt over unchanged interventions parses the stored reply
instead of calling the extractor again; any change of an intervention's
id or text, the question, the parties, the limits, the model or the
prompt version changes the key. Retrieval can go through the run's
`RetrievalCache` (identical passages). Each run's counters (claims,
verdict categories, cache hits, call ids, failures) are kept in
`FactChecker.last_diagnostics` for the `verification.round` log.

A claim the verifier left out keeps no verdict; when the verifier
returned none of the requested verdicts the round fails. Invalid JSON,
schema violations and LLM errors record the round as `failed` and raise
`VerificationFailedError`; `BudgetExceededError` records it as `paused`
and propagates. Without a search service only the local corpus is ever
consulted, exactly as before web search existed.

Web search (`search`, given only when the global capability and the
debate's `web_search_enabled` are on): after local retrieval, a claim is
searched independently on the web (query: the claim's own text without
citation markers, never the debate history nor document text) only when
it is `factual` (party positions are proved only by the party's own
local documents; predictions, opinions and rhetoric are never
verifiable) and either its local evidence is empty or it needs recent
data or legal context (its text has a number, a percentage or year, or
names a law or regulation, see `needs_external_evidence`). At most
`max_searches_per_intervention` claims of one intervention are searched,
each one once (its scope `claim:<id>`), within the service's own
per-debate limit and budget. The results join the claim's evidence under
markers `W1..Wn` (origin `external`) next to the local `E1..En` (origin
`local`). Deterministic rules on top of the existing ones: supporting
and contradicting evidence from local documents and external sources is
a source conflict, never resolved in favor of the external side
(`insufficient_evidence`, high uncertainty, explanation
`_SOURCE_CONFLICT_TEXT`); a verdict whose decisive evidence is only
external is flagged `external_only` (uncertainty at least `medium`);
verdicts with external evidence are never cached. A failed search
(timeout, provider error, budget or pricing refusal, limit) never
produces a verdict: the claim is verified with its local evidence only,
the failure code is kept in `RoundDiagnostics.web_search_failures`, and
a claim left without any evidence says so in its explanation
(`_SEARCH_FAILED_TEXT`).

A reply that fails to parse because the provider cut it (`finish_reason`
`length`, or no reason and JSON that stops mid-structure) is retried once
within the same attempt with twice the token budget, capped at
`RETRY_MAX_TOKENS`; the retry is an ordinary metered call. A second cut
(or no room left to grow) fails the round as `truncated_output: <stage>`;
other unparseable replies, the retry's included, fail as
`invalid_output: <stage>`. The retry runs inside the attempt's timeout
(`AGORA_FACT_CHECK_TIMEOUT_SECONDS`), so a slow retry can still end the
attempt as `timeout`, and a pause or stop cuts it off like any other
call. litellm reports unknown or missing provider reasons as `stop`, so
the open-JSON heuristic (`looks_truncated`) mainly serves adapters that
report no reason at all; it counts brackets over the whole reply, so it
can misjudge text that only quotes brackets.
"""

import hashlib
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Protocol

from pydantic import BaseModel

from agora.billing.budget import BudgetExceededError
from agora.debate.models import Intervention
from agora.knowledge.cache import RetrievalCache
from agora.knowledge.errors import ExternalSourceDisabledError
from agora.knowledge.metadata import source_context
from agora.knowledge.models import (
  Citation,
  Document,
  RetrievalFilters,
  RetrievedPassage,
  citation_excerpt,
)
from agora.knowledge.retrieval import RetrievalService
from agora.llm.ports import (
  ChatMessage,
  LLMClient,
  LLMRequest,
  LLMResponse,
  ReasoningEffort,
)
from agora.observability.llm import log_llm_cache_hit
from agora.personas.models import Participant
from agora.search.models import SearchOutcome
from agora.shared.types import utc_now
from agora.verification.citations import cited_for_claim
from agora.verification.dedup import (
  ClaimTokens,
  claim_tokens,
  tokens_equivalent,
)
from agora.verification.errors import VerificationFailedError
from agora.verification.models import (
  CachedVerdict,
  Claim,
  ClaimKind,
  ClaimVerdict,
  EvidenceRef,
  EvidenceRelation,
  ExternalEvidenceRef,
  RoundVerification,
  RoundVerificationStatus,
  SourceContext,
  Uncertainty,
  VerdictFlag,
  VerificationStatus,
  VerifiedClaim,
)
from agora.verification.ports import (
  ChunkLookup,
  DocumentLookup,
  ExtractionCache,
  VerificationRepository,
)
from agora.verification.prompts import (
  EXTRACTION_PURPOSE,
  FACT_CHECKER_AGENT_ID,
  PROMPT_VERSION,
  VERIFICATION_PURPOSE,
  ClaimView,
  InterventionView,
  NumberedPassage,
  NumberedSource,
  build_extraction_messages,
  build_verification_messages,
  neutralize,
)
from agora.verification.schemas import (
  ExtractedClaim,
  ExtractionOutput,
  VerdictEvidence,
  VerificationOutput,
  VerifierVerdict,
  looks_truncated,
  parse_output,
)

logger = logging.getLogger(__name__)

RETRY_MAX_TOKENS = 8192
"""Ceiling of the token budget of a retry after a truncated reply."""

RetrievalProvider = Callable[[], Awaitable[RetrievalService]]
"""Returns the local retrieval service; may raise when unavailable."""

_NOT_VERIFIABLE_TEXT = (
  'Predicción, opinión o retórica: no se puede comprobar con documentos.'
)
_NO_EVIDENCE_TEXT = (
  'No se han recuperado fragmentos del corpus local sobre esta afirmación.'
)
_NO_PARTY_EVIDENCE_TEXT = (
  'No se han recuperado fragmentos de documentos del partido al que se '
  'atribuye la posición.'
)
_CONFLICT_TEXT = (
  'Los fragmentos recuperados apuntan en direcciones opuestas; no se '
  'puede concluir.'
)
_TEMPORAL_CONFLICT_TEXT = (
  'Los fragmentos que respaldan y contradicen la afirmación proceden de '
  'versiones o fechas distintas de una misma fuente o partido: pueden '
  'reflejar posiciones de momentos diferentes, no una contradicción. Con '
  'este corpus no se puede establecer cuál es la posición actual.'
)
_DOWNGRADED_TEXT = (
  'Ningún fragmento válido respalda ni contradice la afirmación.'
)
_SOURCE_CONFLICT_TEXT = (
  'Los documentos locales y las fuentes externas apuntan en direcciones '
  'opuestas: se reconoce el conflicto entre fuentes y no se resuelve a '
  'favor de ninguna.'
)
_PROGRAM_NOT_PROOF_TEXT = (
  'Un programa electoral documenta lo que propone un partido, no que una '
  'afirmación factual sea cierta ni que una medida logre sus efectos: no '
  'hay otra evidencia que la respalde o contradiga.'
)
_SEARCH_FAILED_TEXT = (
  'No se han recuperado fragmentos del corpus local y la búsqueda web no '
  'ha podido completarse: no hay evidencia para evaluar la afirmación.'
)
_RECENT_OR_LEGAL = re.compile(
  r'\d|%|\b(?:ley|leyes|real decreto|decreto|reglamento|normativa|boe|'
  r'directiva|constituci[oó]n)\b',
  re.IGNORECASE,
)
_SPACE = re.compile(r'\s+')
_TRAILING = re.compile(r'[\s.,;:!?¡¿]+$')
_E_MARKER = re.compile(r'^E[1-9]\d*$')
CITED_SEARCH_LIMIT = 8
"""Passages of the cited document searched for a cited chunk when no
`ChunkLookup` is available."""
MAX_KNOWN_CLAIMS = 20
"""Earlier verified propositions shown to the extractor (most recent)."""


@dataclass(frozen=True)
class RoundFactCheck:
  """Outcome of `verify_round`; `llm_calls` counts this run's calls."""

  verification: RoundVerification
  claims: tuple[VerifiedClaim, ...]
  llm_calls: int = 0


@dataclass
class RoundDiagnostics:
  """Counters of one `verify_round` run (no claim or passage text)."""

  claims_extracted: int = 0
  claims_verifiable: int = 0
  claims_verified: int = 0
  verdicts: dict[str, int] = field(default_factory=dict)
  verification_cache_hits: int = 0
  extraction_cache_hit: bool = False
  evidence_chunk_ids: list[str] = field(default_factory=list)
  llm_call_ids: list[str] = field(default_factory=list)
  failure: str | None = None
  # Web search debates only (`web_search` true): searches launched (or
  # answered from the debate's stored results), failure codes, and the
  # external source ids the verdicts used.
  web_search: bool = False
  web_searches: int = 0
  web_search_failures: list[str] = field(default_factory=list)
  external_source_ids: list[str] = field(default_factory=list)
  # Phase 6.1: claims sharing a representative's verification in the
  # round, claims equivalent to an earlier round's claim (verified on
  # its text, reused when its evidence is unchanged), and passages the
  # speakers cited that reached the verifier.
  claims_deduplicated: int = 0
  claims_equivalent_to_earlier: int = 0
  cited_passages: int = 0

  def count(self, verdicts: Sequence[ClaimVerdict]) -> None:
    self.claims_verified = len(verdicts)
    self.verdicts = {}
    chunks: dict[str, None] = {}
    external: dict[str, None] = {}
    for verdict in verdicts:
      status = verdict.status.value
      self.verdicts[status] = self.verdicts.get(status, 0) + 1
      for evidence in verdict.evidence:
        chunks[evidence.chunk_id] = None
      for source in verdict.external_evidence:
        external[source.source_id] = None
    self.evidence_chunk_ids = list(chunks)
    self.external_source_ids = list(external)


@dataclass(frozen=True)
class _Pending:
  """A verifiable claim with its evidence and cache key."""

  claim: Claim
  passages: tuple[NumberedPassage, ...]
  cache_key: str | None
  external: tuple[NumberedSource, ...] = ()
  search_failed: bool = False
  # The proposition verified: the claim's text, or the text of the
  # equivalent claim it was grouped with (see `_Run._clusters`).
  basis: str = ''

  @property
  def sources(self) -> dict[str, SourceContext]:
    return {
      p.passage.chunk.document_id: p.source
      for p in self.passages
      if p.source is not None
    }


class FactCheckSearch(Protocol):
  """The part of `ExternalSearchService` the fact-checker uses."""

  async def search(
    self,
    query: str,
    *,
    agent_id: str,
    scope: str,
    round_number: int = 0,
    intervention_id: str | None = None,
  ) -> SearchOutcome: ...


def needs_external_evidence(claim: Claim, local_passages: int) -> bool:
  """The fact-checker's selective search rule (see the module doc)."""
  if claim.kind is not ClaimKind.FACTUAL:
    return False
  return local_passages == 0 or bool(_RECENT_OR_LEGAL.search(claim.text))


# Citation markers (`[F1]`, `[W2]`, `[E1, E3]`) left in a claim's text:
# they point into the debate's evidence and mean nothing to a provider.
_CITATION_MARKER = re.compile(
  r'\s*\[\s*[A-Za-z]{1,2}\d+(?:\s*[,;]\s*[A-Za-z]{1,2}\d+)*\s*\]'
)


def search_query(claim_text: str) -> str:
  """The web search query of a claim: its text without citation markers
  (data minimization, brief §6)."""
  return _SPACE.sub(' ', _CITATION_MARKER.sub('', claim_text)).strip()


def normalize_claim_text(text: str) -> str:
  """Case-folded text with collapsed whitespace and no final punctuation."""
  return _TRAILING.sub('', _SPACE.sub(' ', text).strip()).casefold()


class FactChecker:
  """Independent, neutral fact-checker over the local corpus.

  `llm` must be the metered client (every call carries `debate_id`,
  `agent_id='fact_checker'`, `purpose` and `round_number`).
  """

  def __init__(
    self,
    llm: LLMClient,
    repository: VerificationRepository,
    documents: DocumentLookup,
    *,
    retrieval: RetrievalProvider | None,
    model: str,
    search: FactCheckSearch | None = None,
    max_searches_per_intervention: int = 2,
    max_claims_per_intervention: int = 3,
    max_claims_per_round: int = 12,
    max_passages_per_claim: int = 4,
    max_passage_chars: int = 3000,
    extraction_max_tokens: int = 1500,
    verification_max_tokens: int = 2000,
    reasoning_effort: ReasoningEffort | None = None,
    extraction_model: str | None = None,
    extraction_cache: ExtractionCache | None = None,
    retrieval_cache: RetrievalCache | None = None,
    chunks: ChunkLookup | None = None,
  ) -> None:
    if min(max_claims_per_intervention, max_claims_per_round) < 1:
      raise ValueError('claim limits must be positive')
    if min(max_passages_per_claim, max_passage_chars) < 1:
      raise ValueError('passage limits must be positive')
    self._llm = llm
    self._repo = repository
    self._documents = documents
    self._retrieval = retrieval
    self._model = model
    self._max_per_intervention = max_claims_per_intervention
    self._max_per_round = max_claims_per_round
    self._max_passages = max_passages_per_claim
    self._max_chars = max_passage_chars
    self._extraction_tokens = extraction_max_tokens
    self._verification_tokens = verification_max_tokens
    self._reasoning_effort = reasoning_effort
    # `AGORA_CLAIM_EXTRACTION_MODEL`; the verifier model when unset.
    self._extraction_model = extraction_model or model
    self._extraction_cache = extraction_cache
    self._retrieval_cache = retrieval_cache
    # `None`: local corpus only (no search object, no path to the web).
    self._search = search
    self._max_searches = max(0, max_searches_per_intervention)
    # Resolves the chunks speakers cited; without it a cited chunk is
    # looked for by a search restricted to its document.
    self._chunks = chunks
    self.last_diagnostics = RoundDiagnostics()

  @property
  def model(self) -> str:
    return self._model

  @property
  def extraction_model(self) -> str:
    return self._extraction_model

  async def verify_round(
    self,
    *,
    debate_id: str,
    round_number: int,
    question: str,
    interventions: Sequence[Intervention],
    participants: Sequence[Participant],
    attempt: int = 1,
  ) -> RoundFactCheck:
    """Verify the round and persist it under `attempt`; a `completed`
    round is returned from storage without any call."""
    existing = await self._repo.get_round(debate_id, round_number)
    if existing is not None and (
      existing.status is RoundVerificationStatus.COMPLETED
    ):
      stored = await self._repo.list_claims(
        debate_id, round_number=round_number
      )
      return RoundFactCheck(verification=existing, claims=tuple(stored))
    started = RoundVerification(
      debate_id=debate_id,
      round_number=round_number,
      model=self._model,
      attempt=attempt,
    )
    await self._repo.upsert_round(started)
    run = _Run(self, debate_id, round_number, question, participants)
    self.last_diagnostics = run.diagnostics
    try:
      claims, verdicts = await run.execute(interventions)
    except BudgetExceededError:
      run.diagnostics.failure = 'budget'
      await self._finish(started, RoundVerificationStatus.PAUSED, 'budget')
      raise
    except VerificationFailedError as error:
      run.diagnostics.failure = str(error)
      await self._finish(started, RoundVerificationStatus.FAILED, str(error))
      raise
    run.diagnostics.count(verdicts)
    verification = started.model_copy(
      update={
        'status': RoundVerificationStatus.COMPLETED,
        'claim_count': len(claims),
        'completed_at': utc_now(),
      }
    )
    await self._repo.save_round(verification, claims, verdicts)
    by_claim = {v.claim_id: v for v in verdicts}
    return RoundFactCheck(
      verification=verification,
      claims=tuple(
        VerifiedClaim(claim=c, verdict=by_claim.get(c.id)) for c in claims
      ),
      llm_calls=run.llm_calls,
    )

  async def _finish(
    self,
    started: RoundVerification,
    status: RoundVerificationStatus,
    error: str,
  ) -> None:
    await self._repo.upsert_round(
      started.model_copy(
        update={'status': status, 'error': error, 'completed_at': utc_now()}
      )
    )


class _Run:
  """State of one `verify_round` execution."""

  def __init__(
    self,
    checker: FactChecker,
    debate_id: str,
    round_number: int,
    question: str,
    participants: Sequence[Participant],
  ) -> None:
    self._c = checker
    self._debate_id = debate_id
    self._round = round_number
    self._question = question
    self._acronyms = {p.party.id: p.party.acronym for p in participants}
    self._by_acronym = {
      p.party.acronym.casefold(): p.party.id for p in participants
    }
    self._documents: dict[str, Document | None] = {}
    self._corpus: list[Document] | None = None
    self._searched: dict[str, int] = {}
    self._cited: dict[str, tuple[Citation, ...]] = {}
    self._earlier: list[Claim] = []
    self.llm_calls = 0
    self.diagnostics = RoundDiagnostics(web_search=checker._search is not None)

  async def execute(
    self, interventions: Sequence[Intervention]
  ) -> tuple[list[Claim], list[ClaimVerdict]]:
    # Moderator messages and topic changes are never claim sources.
    spoken = [i for i in interventions if i.is_party_turn and i.content.strip()]
    if not spoken:
      return [], []
    self._earlier = await self._earlier_claims()
    claims = await self._extract(spoken)
    self.diagnostics.claims_extracted = len(claims)
    verdicts: list[ClaimVerdict] = []
    pending: list[_Pending] = []
    for claim in claims:
      if not claim.verifiable:
        verdicts.append(
          _deterministic(claim, VerificationStatus.NOT_VERIFIABLE)
        )
    for basis, members in self._clusters([c for c in claims if c.verifiable]):
      self.diagnostics.claims_verifiable += len(members)
      shared = await self._prepare(members, basis)
      for member in members:
        item = replace(shared, claim=member)
        early = await self._early_verdict(item)
        if early is not None:
          verdicts.append(early)
        else:
          pending.append(item)
    verdicts.extend(await self._verify(pending))
    order = {c.id: n for n, c in enumerate(claims)}
    verdicts.sort(key=lambda v: order[v.claim_id])
    return claims, verdicts

  async def _complete_parsed[T: BaseModel](
    self,
    messages: tuple[ChatMessage, ChatMessage],
    purpose: str,
    tokens: int,
    schema: type[T],
  ) -> T:
    """One stage call parsed as `schema`, retried once with more room
    when the provider cut the reply."""
    truncated = VerificationFailedError(f'truncated_output: {purpose}')
    retry_tokens = min(tokens * 2, RETRY_MAX_TOKENS)
    response = await self._complete(messages, purpose, tokens)
    try:
      return parse_output(response.content, schema, purpose)
    except VerificationFailedError as error:
      if not _truncated(response):
        raise
      if retry_tokens <= tokens:
        raise truncated from error
    logger.warning(
      'Debate %s round %d: %s reply cut at %d tokens; retrying with %d',
      self._debate_id,
      self._round,
      purpose,
      tokens,
      retry_tokens,
    )
    response = await self._complete(messages, purpose, retry_tokens)
    try:
      return parse_output(response.content, schema, purpose)
    except VerificationFailedError as error:
      if _truncated(response):
        raise truncated from error
      raise

  async def _complete(
    self, messages: tuple[ChatMessage, ChatMessage], purpose: str, tokens: int
  ) -> LLMResponse:
    # A fresh id the metered client adopts as the ledger `call_id`, so
    # the round's diagnostics can name its calls.
    call_id = uuid.uuid4().hex
    request = LLMRequest(
      messages=messages,
      model=self._model_for(purpose),
      max_tokens=tokens,
      temperature=0.0,
      reasoning_effort=self._c._reasoning_effort,
      metadata={
        'debate_id': self._debate_id,
        'agent_id': FACT_CHECKER_AGENT_ID,
        'purpose': purpose,
        'round_number': str(self._round),
        'llm_call_id': call_id,
      },
    )
    self.llm_calls += 1
    self.diagnostics.llm_call_ids.append(call_id)
    try:
      response = await self._c._llm.complete(request)
    except BudgetExceededError:
      raise
    except Exception as error:
      raise VerificationFailedError(
        f'llm_error: {purpose} ({type(error).__name__})'
      ) from error
    return response

  async def _extract(self, spoken: Sequence[Intervention]) -> list[Claim]:
    views = [
      InterventionView(
        intervention_id=i.id,
        party_id=i.speaker_id if i.speaker_id in self._acronyms else None,
        party_label=f'@{self._acronyms.get(i.speaker_id, i.speaker_id)}',
        content=i.content,
      )
      for i in spoken
    ]
    messages = build_extraction_messages(
      question=self._question,
      round_number=self._round,
      interventions=views,
      parties=list(self._acronyms.items()),
      max_claims_per_intervention=self._c._max_per_intervention,
      known_claims=self._known_claims(),
    )
    output = await self._extraction(messages)
    return self._accept(output.claims, {i.id: i for i in spoken})

  def _model_for(self, purpose: str) -> str:
    if purpose == EXTRACTION_PURPOSE:
      return self._c._extraction_model
    return self._c._model

  async def _extraction(
    self, messages: tuple[ChatMessage, ChatMessage]
  ) -> ExtractionOutput:
    """The extractor's parsed reply, from the cache when this exact
    prompt was already answered (same model and prompt version)."""
    cache = self._c._extraction_cache
    model = self._c._extraction_model
    key = extraction_cache_key(messages, model)
    if cache is not None:
      stored = await cache.get_cached_extraction(key)
      if stored is not None:
        try:
          output = ExtractionOutput.model_validate_json(stored)
        except ValueError:
          output = None  # unreadable entry: extract again
        if output is not None:
          self.diagnostics.extraction_cache_hit = True
          log_llm_cache_hit(
            'claim_extraction',
            purpose=EXTRACTION_PURPOSE,
            agent_id=FACT_CHECKER_AGENT_ID,
            model=model,
            debate_id=self._debate_id,
          )
          return output
    output = await self._complete_parsed(
      messages,
      EXTRACTION_PURPOSE,
      self._c._extraction_tokens,
      ExtractionOutput,
    )
    if cache is not None:
      await cache.put_cached_extraction(
        key, output.model_dump_json(), model=model
      )
    return output

  def _accept(
    self,
    extracted: Sequence[ExtractedClaim],
    by_id: dict[str, Intervention],
  ) -> list[Claim]:
    claims: list[Claim] = []
    per_intervention: dict[str, int] = {}
    seen: set[tuple[str, str, str, str | None]] = set()
    for item in extracted:
      if len(claims) >= self._c._max_per_round:
        break
      intervention = by_id.get(item.intervention_id)
      if intervention is None:
        continue
      quote = _exact_quote(intervention.content, item.quote)
      if quote is None:
        continue
      target = self._target(item)
      if item.kind is ClaimKind.PARTY_POSITION and target is None:
        continue  # a position must be attributable to a participant
      key = (
        intervention.id,
        normalize_claim_text(item.text),
        item.kind.value,
        target,
      )
      count = per_intervention.get(intervention.id, 0)
      if key in seen or count >= self._c._max_per_intervention:
        continue
      seen.add(key)
      per_intervention[intervention.id] = count + 1
      claim_id = _claim_id(self._debate_id, self._round, len(claims))
      self._cited[claim_id] = cited_for_claim(intervention, quote)
      claims.append(
        Claim(
          id=claim_id,
          debate_id=self._debate_id,
          round_number=self._round,
          intervention_id=intervention.id,
          speaker_id=intervention.speaker_id,
          party_id=intervention.speaker_id
          if intervention.speaker_id in self._acronyms
          else None,
          target_party_id=target,
          kind=item.kind,
          quote=quote,
          text=' '.join(item.text.split()),
        )
      )
    return claims

  def _target(self, item: ExtractedClaim) -> str | None:
    if item.kind is not ClaimKind.PARTY_POSITION:
      return None
    raw = (item.target_party_id or '').strip().lstrip('@')
    if raw in self._acronyms:
      return raw
    return self._by_acronym.get(raw.casefold())

  def _target_label(self, claim: Claim) -> str | None:
    target = claim.target_party_id
    if target is None:
      return None
    return f'{target} (@{self._acronyms[target]})'

  async def _earlier_claims(self) -> list[Claim]:
    """Verifiable claims of the debate's earlier rounds with a verdict."""
    stored = await self._c._repo.list_claims(self._debate_id)
    return [
      item.claim
      for item in stored
      if item.claim.round_number < self._round
      and item.claim.verifiable
      and item.verdict is not None
    ]

  def _known_claims(self) -> list[str]:
    """The most recent distinct earlier propositions, for the extractor."""
    known: dict[str, str] = {}
    for claim in reversed(self._earlier):
      known.setdefault(normalize_claim_text(claim.text), claim.text)
      if len(known) >= MAX_KNOWN_CLAIMS:
        break
    return list(reversed(known.values()))

  def _clusters(self, claims: Sequence[Claim]) -> list[tuple[str, list[Claim]]]:
    """Equivalent claims of the round grouped under their first one, and
    the proposition each group is verified on: the text of an equivalent
    claim of an earlier round when there is one (its verdict is then
    reused from the cache if the evidence did not change), else the
    first member's text."""
    earlier = [(c, claim_tokens(c.text)) for c in self._earlier]
    groups: list[tuple[str, ClaimTokens, list[Claim]]] = []
    for claim in claims:
      tokens = claim_tokens(claim.text)
      group = next(
        (g for g in groups if _same_proposition(g[2][0], g[1], claim, tokens)),
        None,
      )
      if group is not None:
        group[2].append(claim)
        self.diagnostics.claims_deduplicated += 1
        continue
      match = next(
        (c for c, t in earlier if _same_proposition(c, t, claim, tokens)),
        None,
      )
      if match is not None:
        self.diagnostics.claims_equivalent_to_earlier += 1
      basis = claim.text if match is None else match.text
      groups.append((basis, tokens, [claim]))
    return [(basis, members) for basis, _, members in groups]

  async def _prepare(self, members: Sequence[Claim], basis: str) -> _Pending:
    """Evidence of a group of equivalent claims (first member first)."""
    claim = members[0]
    cited: list[Citation] = []
    for member in members:
      for citation in self._cited.get(member.id, ()):
        if citation not in cited:
          cited.append(citation)
    passages = await self._passages(claim, basis, cited)
    numbered: list[NumberedPassage] = []
    for n, passage in enumerate(passages, start=1):
      numbered.append(
        NumberedPassage(
          marker=f'E{n}',
          passage=passage,
          source=await self._source(passage.chunk.document_id),
        )
      )
    external, failed = await self._external(claim, len(passages))
    return _Pending(
      claim,
      tuple(numbered),
      None if external else await self._cache_key(claim, basis, passages),
      external=external,
      search_failed=failed,
      basis=basis,
    )

  async def _external(
    self, claim: Claim, local_passages: int
  ) -> tuple[tuple[NumberedSource, ...], bool]:
    """The claim's external sources (none without a search service or
    when the rule does not apply) and whether its search failed."""
    search = self._c._search
    if search is None or not needs_external_evidence(claim, local_passages):
      return (), False
    used = self._searched.get(claim.intervention_id, 0)
    if used >= self._c._max_searches:
      return (), False
    self._searched[claim.intervention_id] = used + 1
    self.diagnostics.web_searches += 1
    try:
      outcome = await search.search(
        search_query(claim.text),
        agent_id=FACT_CHECKER_AGENT_ID,
        scope=f'claim:{claim.id}',
        round_number=self._round,
        intervention_id=claim.intervention_id,
      )
    except Exception as error:
      # Never a fabricated result: local evidence only, failure noted.
      code = (
        getattr(error, 'code', None)
        or getattr(error, 'reason', None)
        or type(error).__name__
      )
      self.diagnostics.web_search_failures.append(str(code))
      logger.warning(
        'Debate %s: fact-check web search failed (%s); local evidence only',
        self._debate_id,
        code,
        extra={
          'event': 'search.skipped',
          'debate_id': self._debate_id,
          'agent_id': FACT_CHECKER_AGENT_ID,
          'error': str(code),
        },
      )
      return (), True
    return (
      tuple(
        NumberedSource(marker=f'W{n}', source=source)
        for n, source in enumerate(outcome.sources, start=1)
      ),
      False,
    )

  async def _document(self, document_id: str) -> Document | None:
    if document_id not in self._documents:
      self._documents[document_id] = await self._c._documents.get(document_id)
    return self._documents[document_id]

  async def _source(self, document_id: str) -> SourceContext | None:
    """Temporal metadata of a passage's document, from SQLite."""
    document = await self._document(document_id)
    if document is None:
      return None
    if self._corpus is None:
      self._corpus = await self._c._documents.list_documents()
    return source_context(document, self._corpus)

  async def _passages(
    self, claim: Claim, basis: str, cited: Sequence[Citation]
  ) -> tuple[RetrievedPassage, ...]:
    """The passages the speakers cited for the claim first, then those
    retrieved for its proposition (the target party's documents, then
    the whole corpus), within the passage and character limits. A cited
    passage is evidence to evaluate, never a verdict."""
    service = await self._service()
    if service is None and self._c._chunks is None:
      return ()
    first: list[RetrievedPassage] = []
    for citation in cited:
      found = await self._cited_passage(service, citation, claim, basis)
      if found is not None:
        first.append(found)
    retrieved: list[RetrievedPassage] = []
    if service is not None:
      if claim.target_party_id is not None:
        retrieved += await self._search(
          service,
          basis,
          RetrievalFilters(party_ids=(claim.target_party_id,)),
        )
      retrieved += await self._search(service, basis, None)
    origins = {p.chunk.chunk_id: 'cited' for p in first}
    selected: list[RetrievedPassage] = []
    seen: set[str] = set()
    used = 0
    for passage in (*first, *retrieved):
      size = len(passage.chunk.text)
      if passage.chunk.chunk_id in seen or used + size > self._c._max_chars:
        continue
      seen.add(passage.chunk.chunk_id)
      used += size
      selected.append(passage)
      if len(selected) >= self._c._max_passages:
        break
    self.diagnostics.cited_passages += sum(
      1 for p in selected if p.chunk.chunk_id in origins
    )
    self._log_retrieval(claim, cited, selected, origins)
    return tuple(selected)

  async def _cited_passage(
    self,
    service: RetrievalService | None,
    citation: Citation,
    claim: Claim,
    basis: str,
  ) -> RetrievedPassage | None:
    """The full chunk a speaker cited, or `None` when it is gone."""
    lookup = self._c._chunks
    if lookup is None:
      if service is None:
        return None
      # Without a chunk lookup: a search restricted to the cited
      # document, keeping only the cited chunk.
      found = await self._search(
        service,
        f'{claim.quote} {basis}',
        RetrievalFilters(document_ids=(citation.document_id,)),
        limit=CITED_SEARCH_LIMIT,
      )
      return next(
        (p for p in found if p.chunk.chunk_id == citation.chunk_id), None
      )
    try:
      chunk = await lookup.get_chunk(citation.chunk_id)
    except Exception as error:
      logger.warning(
        'Debate %s: cited chunk lookup failed (%s)',
        self._debate_id,
        type(error).__name__,
      )
      return None
    if chunk is None:
      return None
    document = await self._document(chunk.document_id)
    if document is None:
      return None  # unknown provenance: never evidence
    return RetrievedPassage(
      chunk=chunk,
      score=0.0,
      filename=document.filename,
      party_id=document.party_id,
      source_type=document.source_type,
    )

  def _log_retrieval(
    self,
    claim: Claim,
    cited: Sequence[Citation],
    selected: Sequence[RetrievedPassage],
    origins: Mapping[str, str],
  ) -> None:
    """`fact_check.retrieval`: ids, scores and origins, never text."""
    logger.info(
      'Debate %s round %d: fact-check evidence for %s: %d passages',
      self._debate_id,
      self._round,
      claim.id,
      len(selected),
      extra={
        'event': 'fact_check.retrieval',
        'debate_id': self._debate_id,
        'round_number': self._round,
        'claim_id': claim.id,
        'claim_kind': claim.kind.value,
        'cited_chunk_ids': [c.chunk_id for c in cited],
        'passages': [
          {
            'chunk_id': p.chunk.chunk_id,
            'origin': origins.get(p.chunk.chunk_id, 'retrieved'),
            'score': None if p.chunk.chunk_id in origins else round(p.score, 4),
          }
          for p in selected
        ],
      },
    )

  async def _service(self) -> RetrievalService | None:
    if self._c._retrieval is None:
      return None
    try:
      service = await self._c._retrieval()
    except Exception as error:
      logger.warning(
        'Debate %s: fact-check retrieval unavailable (%s)',
        self._debate_id,
        type(error).__name__,
      )
      return None
    if not isinstance(service, RetrievalService):
      raise ExternalSourceDisabledError(
        'the fact-checker only consults the local retrieval service'
      )
    return service

  async def _search(
    self,
    service: RetrievalService,
    query: str,
    filters: RetrievalFilters | None,
    *,
    limit: int | None = None,
  ) -> list[RetrievedPassage]:
    cache = self._c._retrieval_cache
    limit = limit or self._c._max_passages
    try:
      if cache is None:
        report = await service.search(query, filters=filters, limit=limit)
      else:
        report = await cache.search(
          service, query, filters=filters, limit=limit
        )
    except Exception as error:
      logger.warning(
        'Debate %s: fact-check search failed (%s); no evidence',
        self._debate_id,
        type(error).__name__,
      )
      return []
    return list(report.result.passages)

  async def _cache_key(
    self, claim: Claim, basis: str, passages: Sequence[RetrievedPassage]
  ) -> str | None:
    fingerprints: list[str] = []
    for passage in passages:
      document = await self._document(passage.chunk.document_id)
      if document is None or document.embedding_space is None:
        return None  # unknown provenance: never cached
      # Temporal metadata is part of the prompt: editing it invalidates.
      fingerprints.append(
        f'{passage.chunk.chunk_id}@{document.content_hash}'
        f'@{document.embedding_space}@{document.publication_date or ""}'
        f'@{document.effective_date or ""}@{document.document_version or ""}'
        f'@{document.source_key or ""}'
      )
    payload = json.dumps(
      [
        normalize_claim_text(basis),
        claim.kind.value,
        claim.target_party_id or '',
        self._c._model,
        PROMPT_VERSION,
        sorted(fingerprints),
      ],
      ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()

  async def _early_verdict(self, item: _Pending) -> ClaimVerdict | None:
    """Deterministic or cached verdict, or `None` when a call is needed."""
    claim = item.claim
    if not item.passages and not item.external:
      return _deterministic(
        claim,
        VerificationStatus.INSUFFICIENT_EVIDENCE,
        _SEARCH_FAILED_TEXT if item.search_failed else _NO_EVIDENCE_TEXT,
      )
    if claim.target_party_id is not None and not any(
      p.passage.party_id == claim.target_party_id for p in item.passages
    ):
      return _deterministic(
        claim,
        VerificationStatus.INSUFFICIENT_EVIDENCE,
        _NO_PARTY_EVIDENCE_TEXT,
      )
    if item.cache_key is None:
      return None
    cached = await self._c._repo.get_cached(item.cache_key)
    if cached is None:
      return None
    # A cache hit bypasses the metered client: log it so cache
    # statistics exist next to the `llm.call.*` events.
    self.diagnostics.verification_cache_hits += 1
    log_llm_cache_hit(
      'verification',
      purpose=VERIFICATION_PURPOSE,
      agent_id=FACT_CHECKER_AGENT_ID,
      model=cached.model,
      debate_id=self._debate_id,
    )
    markers = {p.passage.chunk.chunk_id: p.marker for p in item.passages}
    evidence = tuple(
      e.model_copy(update={'marker': markers[e.chunk_id]})
      for e in cached.evidence
      if e.chunk_id in markers
    )
    return _settle(
      claim,
      cached.status,
      cached.explanation,
      cached.uncertainty,
      evidence,
      item.sources,
      model=cached.model,
      cache_key=cached.cache_key,
      from_cache=True,
    )

  async def _verify(self, pending: Sequence[_Pending]) -> list[ClaimVerdict]:
    """Verdicts of one batched call; claims verified on the same
    proposition with the same evidence share one entry.

    Each distinct passage is rendered once per request under a request
    marker (`E1..En` over the whole batch) and every claim lists the
    markers of its own passages; the verifier's markers are mapped back
    to each claim's own `E1..` before the deterministic rules, and a
    marker of another claim's passage is dropped like an unknown one."""
    if not pending:
      return []
    groups: dict[tuple[str, str, str, str, str], list[_Pending]] = {}
    for item in pending:
      key = (
        normalize_claim_text(item.basis or item.claim.text),
        item.claim.kind.value,
        item.claim.target_party_id or '',
        ' '.join(e.source.source_id for e in item.external),
        ' '.join(p.passage.chunk.chunk_id for p in item.passages),
      )
      groups.setdefault(key, []).append(item)
    table: dict[str, str] = {}
    views: dict[str, list[_Pending]] = {}
    shown: list[ClaimView] = []
    for n, members in enumerate(groups.values(), start=1):
      ref = f'A{n}'
      views[ref] = members
      first = members[0]
      shown.append(
        ClaimView(
          ref=ref,
          claim=first.claim,
          target_label=self._target_label(first.claim),
          passages=tuple(
            replace(
              p,
              marker=table.setdefault(
                p.passage.chunk.chunk_id, f'E{len(table) + 1}'
              ),
            )
            for p in first.passages
          ),
          external=first.external,
        )
      )
    messages = build_verification_messages(shown)
    output = await self._complete_parsed(
      messages,
      VERIFICATION_PURPOSE,
      self._c._verification_tokens,
      VerificationOutput,
    )
    returned: dict[str, VerifierVerdict] = {}
    for raw_verdict in output.verdicts:
      returned.setdefault(raw_verdict.claim_ref.strip(), raw_verdict)
    if not any(ref in returned for ref in views):
      raise VerificationFailedError('invalid_output: no verdicts returned')
    verdicts: list[ClaimVerdict] = []
    written: set[str] = set()
    for ref, members in views.items():
      raw = returned.get(ref)
      if raw is None:
        logger.warning(
          'Debate %s: verifier omitted claim %s', self._debate_id, ref
        )
        continue
      for item in members:
        local = _localize(raw, item, table)
        verdict = _from_verifier(item, local, self._c._model)
        verdicts.append(verdict)
        if item.cache_key is not None and item.cache_key not in written:
          written.add(item.cache_key)
          await self._c._repo.put_cached(
            CachedVerdict(
              cache_key=item.cache_key,
              status=verdict.status,
              explanation=verdict.explanation,
              uncertainty=verdict.uncertainty,
              evidence=verdict.evidence,
              flags=verdict.flags,
              model=self._c._model,
            )
          )
    return verdicts


def _same_proposition(
  a: Claim, a_tokens: ClaimTokens, b: Claim, b_tokens: ClaimTokens
) -> bool:
  return (
    a.kind is b.kind
    and a.target_party_id == b.target_party_id
    and tokens_equivalent(a_tokens, b_tokens, a.kind)
  )


def _localize(
  raw: VerifierVerdict, item: _Pending, table: Mapping[str, str]
) -> VerifierVerdict:
  """`raw` with request markers (`E7`) turned into the claim's own
  (`E1`); local markers of other claims become unknown (dropped)."""
  own = {table[p.passage.chunk.chunk_id]: p.marker for p in item.passages}
  evidence: list[VerdictEvidence] = []
  for ref in raw.evidence:
    marker = ref.marker.strip().strip('[]')
    if _E_MARKER.match(marker):
      marker = own.get(marker, f'?{marker}')
    evidence.append(ref.model_copy(update={'marker': marker}))
  return raw.model_copy(update={'evidence': tuple(evidence)})


def extraction_cache_key(messages: Sequence[ChatMessage], model: str) -> str:
  """Hash of the exact extraction prompt (intervention ids and texts,
  question, parties, limits), the model and `PROMPT_VERSION`."""
  payload = json.dumps(
    [
      'claim-extraction',
      PROMPT_VERSION,
      model,
      [[m.role, m.content] for m in messages],
    ],
    ensure_ascii=False,
  )
  return hashlib.sha256(payload.encode()).hexdigest()


def _truncated(response: LLMResponse) -> bool:
  """The provider cut the reply: it said so, or reported no reason and
  the JSON stops mid-structure. An explicit other reason is trusted."""
  if response.finish_reason == 'length':
    return True
  return response.finish_reason is None and looks_truncated(response.content)


def _exact_quote(content: str, quote: str) -> str | None:
  """The quote as written in `content`, or `None` when it is not there.

  The extractor saw the neutralized text, whose characters map one to
  one onto the original, so a quote is located in either form.
  """
  if not quote.strip():
    return None
  start = content.find(quote)
  if start < 0:
    start = neutralize(content).find(quote)
  if start < 0:
    return None
  return content[start : start + len(quote)]


def _claim_id(debate_id: str, round_number: int, position: int) -> str:
  digest = hashlib.sha256(f'{debate_id}|{round_number}|{position}'.encode())
  return 'clm-' + digest.hexdigest()[:16]


def _deterministic(
  claim: Claim,
  status: VerificationStatus,
  explanation: str = _NOT_VERIFIABLE_TEXT,
) -> ClaimVerdict:
  uncertainty = (
    Uncertainty.LOW
    if status is VerificationStatus.NOT_VERIFIABLE
    else Uncertainty.HIGH
  )
  return ClaimVerdict(
    claim_id=claim.id,
    status=status,
    explanation=explanation,
    uncertainty=uncertainty,
  )


def _from_verifier(
  item: _Pending, raw: VerifierVerdict, model: str
) -> ClaimVerdict:
  by_marker = {p.marker: p for p in item.passages}
  by_web = {e.marker: e for e in item.external}
  evidence: list[EvidenceRef] = []
  external: list[ExternalEvidenceRef] = []
  used: set[str] = set()
  program_only = False
  for ref in raw.evidence:
    marker = ref.marker.strip().strip('[]')
    found = by_web.get(marker)
    if found is not None and marker not in used:
      used.add(marker)
      external.append(
        ExternalEvidenceRef.of(marker, found.source, ref.relation)
      )
      continue
    numbered = by_marker.get(marker)
    if numbered is None or marker in used:
      continue  # unknown markers are dropped, never fabricated
    used.add(marker)
    passage, source = numbered.passage, numbered.source
    relation = ref.relation
    if (
      item.claim.kind is ClaimKind.FACTUAL
      and _program_of_a_party(passage)
      and relation is not EvidenceRelation.CONTEXT
    ):
      # A program shows what a party proposes, never that a factual
      # claim (or the outcome of its own measure) is true.
      relation = EvidenceRelation.CONTEXT
      program_only = True
    evidence.append(
      EvidenceRef(
        marker=marker,
        document_id=passage.chunk.document_id,
        chunk_id=passage.chunk.chunk_id,
        filename=passage.filename,
        party_id=passage.party_id,
        excerpt=citation_excerpt(passage.chunk.text),
        relation=relation,
        publication_date=None if source is None else source.publication_date,
        document_version=None if source is None else source.document_version,
      )
    )
  status, explanation = raw.status, raw.explanation
  uncertainty = raw.uncertainty
  if (
    program_only
    and status in _DECISIVE
    and not _decisive(status, evidence)
    and not _decisive(status, external)
  ):
    status = VerificationStatus.INSUFFICIENT_EVIDENCE
    explanation = _PROGRAM_NOT_PROOF_TEXT
    uncertainty = Uncertainty.HIGH
  return _settle(
    item.claim,
    status,
    explanation,
    uncertainty,
    tuple(evidence),
    item.sources,
    model=model,
    cache_key=item.cache_key,
    from_cache=False,
    external=tuple(external),
  )


_DECISIVE = (VerificationStatus.SUPPORTED, VerificationStatus.CONTRADICTED)


def _program_of_a_party(passage: RetrievedPassage) -> bool:
  return passage.source_type == 'party_program' and passage.party_id is not None


def _settle(
  claim: Claim,
  status: VerificationStatus,
  explanation: str,
  uncertainty: Uncertainty,
  evidence: tuple[EvidenceRef, ...],
  sources: Mapping[str, SourceContext],
  *,
  model: str | None,
  cache_key: str | None,
  from_cache: bool,
  external: tuple[ExternalEvidenceRef, ...] = (),
) -> ClaimVerdict:
  """Apply the deterministic rules to a verifier (or cached) outcome.

  `sources` maps document ids to their current temporal metadata; flags
  are recomputed from it, so a reused verdict reflects the corpus."""
  if not claim.verifiable:
    return _deterministic(claim, VerificationStatus.NOT_VERIFIABLE)
  if claim.target_party_id is not None:
    # Only the target party's own documents prove or refute its position.
    evidence = tuple(
      e
      if e.party_id == claim.target_party_id
      or e.relation is EvidenceRelation.CONTEXT
      else e.model_copy(update={'relation': EvidenceRelation.CONTEXT})
      for e in evidence
    )
  relations = {e.relation for e in evidence} | {e.relation for e in external}
  decisive_relations = {
    EvidenceRelation.SUPPORTS,
    EvidenceRelation.CONTRADICTS,
  }
  conflicting = decisive_relations <= relations
  # Local and external evidence pointing in opposite directions.
  cross = (
    conflicting
    and bool({e.relation for e in evidence} & decisive_relations)
    and bool({e.relation for e in external} & decisive_relations)
    and not decisive_relations <= {e.relation for e in evidence}
  )
  flags: list[VerdictFlag] = []
  temporal = conflicting and _temporal_conflict(evidence, sources)
  if status is VerificationStatus.NOT_VERIFIABLE:
    evidence = ()
    external = ()
  elif temporal:
    flags.append(VerdictFlag.TEMPORAL_CONFLICT)
    status = VerificationStatus.INSUFFICIENT_EVIDENCE
    explanation = _TEMPORAL_CONFLICT_TEXT
    uncertainty = Uncertainty.HIGH
  elif conflicting and status in (
    VerificationStatus.SUPPORTED,
    VerificationStatus.CONTRADICTED,
  ):
    status = VerificationStatus.INSUFFICIENT_EVIDENCE
    explanation = _SOURCE_CONFLICT_TEXT if cross else _CONFLICT_TEXT
    uncertainty = Uncertainty.HIGH
  elif (
    status is VerificationStatus.SUPPORTED
    and EvidenceRelation.SUPPORTS not in relations
  ) or (
    status is VerificationStatus.CONTRADICTED
    and EvidenceRelation.CONTRADICTS not in relations
  ):
    status = VerificationStatus.INSUFFICIENT_EVIDENCE
    explanation = _DOWNGRADED_TEXT
    uncertainty = Uncertainty.HIGH
  if conflicting and uncertainty is Uncertainty.LOW:
    uncertainty = Uncertainty.MEDIUM
  decisive = _decisive(status, evidence)
  if decisive:
    contexts = [sources.get(e.document_id) for e in decisive]
    if all(c is None or c.publication_date is None for c in contexts):
      flags.append(VerdictFlag.UNDATED_SOURCE)
    if any(c is not None and c.has_versions for c in contexts):
      flags.append(VerdictFlag.MULTIPLE_VERSIONS)
    if flags and uncertainty is Uncertainty.LOW:
      uncertainty = Uncertainty.MEDIUM
  elif external_decisive := _decisive(status, external):
    # A search snippet alone is never sufficient proof by itself.
    flags.append(VerdictFlag.EXTERNAL_ONLY)
    if all(e.published_date is None for e in external_decisive):
      flags.append(VerdictFlag.UNDATED_SOURCE)
    if uncertainty is Uncertainty.LOW:
      uncertainty = Uncertainty.MEDIUM
  return ClaimVerdict(
    claim_id=claim.id,
    status=status,
    explanation=explanation,
    uncertainty=uncertainty,
    evidence=evidence,
    external_evidence=external,
    flags=tuple(flags),
    model=model,
    cache_key=cache_key,
    from_cache=from_cache,
  )


def _decisive[R: (EvidenceRef, ExternalEvidenceRef)](
  status: VerificationStatus, evidence: Sequence[R]
) -> list[R]:
  """The evidence a `supported` / `contradicted` verdict rests on."""
  relation = {
    VerificationStatus.SUPPORTED: EvidenceRelation.SUPPORTS,
    VerificationStatus.CONTRADICTED: EvidenceRelation.CONTRADICTS,
  }.get(status)
  return [e for e in evidence if e.relation is relation]


def _temporal_conflict(
  evidence: Sequence[EvidenceRef], sources: Mapping[str, SourceContext]
) -> bool:
  """Supporting and contradicting passages come from different versions
  of one source, or from documents of one party with different known
  publication dates."""
  supports = [e for e in evidence if e.relation is EvidenceRelation.SUPPORTS]
  contradicts = [
    e for e in evidence if e.relation is EvidenceRelation.CONTRADICTS
  ]
  for s in supports:
    for c in contradicts:
      if s.document_id == c.document_id:
        continue
      a, b = sources.get(s.document_id), sources.get(c.document_id)
      if a is None or b is None:
        continue
      if a.source_key is not None and (
        a.source_key == b.source_key and a.party_id == b.party_id
      ):
        return True
      if (
        a.party_id is not None
        and a.party_id == b.party_id
        and a.publication_date is not None
        and b.publication_date is not None
        and a.publication_date != b.publication_date
      ):
        return True
  return False
