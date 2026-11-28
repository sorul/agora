"""Verification domain models: claims, evidence and verdicts.

`VerificationStatus` is the outcome of checking a claim against the local
corpus. It is unrelated to `EvidenceStatus` (citation validation of an
intervention): a valid citation proves a passage was retrieved, not that
a claim is true.

Absence of evidence yields `insufficient_evidence`, never `contradicted`:
a claim is contradicted only when a retrieved passage contradicts it.
Predictions, opinions and rhetoric are always `not_verifiable`.

In a web search debate a verdict may also rest on external sources
(`ClaimVerdict.external_evidence`, origin `external`, markers `W1`..),
always kept apart from the local evidence (origin `local`).
"""

import hashlib
import re
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agora.knowledge.models import CITATION_EXCERPT_MAX_CHARS
from agora.knowledge.models import SourceContext as SourceContext  # re-export
from agora.search.models import ExternalCitation, ExternalSource
from agora.shared.types import NonEmptyStr, UtcDatetime, utc_now

CLAIM_TEXT_MAX_CHARS = 500
EXPLANATION_MAX_CHARS = 600

EvidenceMarker = Annotated[str, Field(pattern=r'^E[1-9]\d*$')]
RoundNumber = Annotated[int, Field(ge=1)]


class VerificationStatus(StrEnum):
  SUPPORTED = 'supported'
  CONTRADICTED = 'contradicted'
  INSUFFICIENT_EVIDENCE = 'insufficient_evidence'
  NOT_VERIFIABLE = 'not_verifiable'


class ClaimKind(StrEnum):
  """`party_position` attributes a stance to a party (`target_party_id`)."""

  FACTUAL = 'factual'
  PARTY_POSITION = 'party_position'
  PREDICTION = 'prediction'
  OPINION = 'opinion'
  RHETORICAL = 'rhetorical'


VERIFIABLE_KINDS = frozenset({ClaimKind.FACTUAL, ClaimKind.PARTY_POSITION})


class Uncertainty(StrEnum):
  LOW = 'low'
  MEDIUM = 'medium'
  HIGH = 'high'


class EvidenceRelation(StrEnum):
  SUPPORTS = 'supports'
  CONTRADICTS = 'contradicts'
  CONTEXT = 'context'


class VerdictFlag(StrEnum):
  """Deterministic review flags about the temporal context of a verdict.

  `temporal_conflict`: supporting and contradicting evidence come from
  different versions (or dates) of one source or party, which may record
  different historical positions; the verdict is never `supported` or
  `contradicted` then. `undated_source`: every decisive passage comes from
  a document without publication date. `multiple_versions`: a decisive
  passage comes from a source with other versions in the corpus (the
  newest is never preferred automatically, nor an older one deemed
  false). The last two raise the uncertainty to at least `medium`.
  """

  TEMPORAL_CONFLICT = 'temporal_conflict'
  UNDATED_SOURCE = 'undated_source'
  MULTIPLE_VERSIONS = 'multiple_versions'
  # Web search debates: the decisive evidence is only external search
  # results (a snippet alone is never sufficient proof: uncertainty at
  # least `medium`).
  EXTERNAL_ONLY = 'external_only'


class RoundVerificationStatus(StrEnum):
  """`not_applicable`: fact-checking disabled; such a round
  was never checked and must not be shown as verified. `skipped`:
  the verification failed and the moderator continued without it; it is
  never shown as verified either (its `error` keeps the last failure)."""

  PENDING = 'pending'
  COMPLETED = 'completed'
  FAILED = 'failed'
  PAUSED = 'paused'
  CANCELLED = 'cancelled'
  NOT_APPLICABLE = 'not_applicable'
  SKIPPED = 'skipped'


class ClaimResolution(StrEnum):
  """What the responsible speaker did about a `contradicted` claim.

  Only an explicit entry in the trailing correction metadata block of a
  later intervention of that speaker changes it (`reconoce` →
  `acknowledged`, `rectifica` → `corrected`; see
  `orchestration.corrections`); silence never does, and `corrected` is
  final. Claims with any other verdict stay `open` and are never
  resolvable.
  """

  OPEN = 'open'
  ACKNOWLEDGED = 'acknowledged'
  CORRECTED = 'corrected'


RESOLUTION_RANK = {
  ClaimResolution.OPEN: 0,
  ClaimResolution.ACKNOWLEDGED: 1,
  ClaimResolution.CORRECTED: 2,
}

CLAIM_REF_PREFIX = 'V-'
CLAIM_REF_HEX = 6
_CLAIM_ID = re.compile(r'^clm-([0-9a-f]{16})$')


def _ref_hex(claim_id: str) -> str:
  """The hash part of a `clm-…` id, else the sha256 of the id."""
  match = _CLAIM_ID.match(claim_id)
  if match is not None:
    return match.group(1)
  return hashlib.sha256(claim_id.encode()).hexdigest()


def claim_ref(claim_id: str) -> str:
  """Short stable reference (`V-` + 6 hex) of a claim, before any
  collision handling (see `assign_claim_refs`)."""
  return CLAIM_REF_PREFIX + _ref_hex(claim_id)[:CLAIM_REF_HEX]


def assign_claim_refs(claim_ids: Iterable[str]) -> dict[str, str]:
  """References of a debate's claims, unique within it.

  `claim_ids` must be in storage order (round, then position). The first
  claim with a given 6-hex prefix keeps `V-` + 6 hex; a later colliding
  one gets the shortest longer prefix not used yet. Claims are only ever
  appended after earlier completed rounds, so an assigned reference never
  changes. With 6 hex digits (16.7 M values) a debate of 100 claims
  collides with probability ≈ 3·10⁻⁴.
  """
  refs: dict[str, str] = {}
  used: set[str] = set()
  for claim_id in claim_ids:
    digits = _ref_hex(claim_id)
    length = CLAIM_REF_HEX
    ref = CLAIM_REF_PREFIX + digits[:length]
    while ref in used and length < len(digits):
      length += 1
      ref = CLAIM_REF_PREFIX + digits[:length]
    used.add(ref)
    refs[claim_id] = ref
  return refs


class Claim(BaseModel):
  """A claim extracted from an intervention.

  `quote` is an exact substring of the intervention content; `text` is
  its normalized, self-contained restatement.
  """

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  debate_id: NonEmptyStr
  round_number: RoundNumber
  intervention_id: NonEmptyStr
  speaker_id: NonEmptyStr
  party_id: NonEmptyStr | None = None
  target_party_id: NonEmptyStr | None = None
  kind: ClaimKind
  quote: Annotated[str, Field(min_length=1, max_length=CLAIM_TEXT_MAX_CHARS)]
  text: Annotated[NonEmptyStr, Field(max_length=CLAIM_TEXT_MAX_CHARS)]

  @property
  def verifiable(self) -> bool:
    return self.kind in VERIFIABLE_KINDS


class EvidenceRef(BaseModel):
  """A retrieved passage the verdict relies on, under its per-claim
  marker (`E1..En`). `publication_date` and `document_version` are a
  snapshot of the document's metadata when it was verified (`None` when
  unknown, and for evidence stored before they existed), so a historical
  verdict stays explainable after the metadata is edited."""

  model_config = ConfigDict(frozen=True)

  marker: EvidenceMarker
  document_id: NonEmptyStr
  chunk_id: NonEmptyStr
  filename: NonEmptyStr
  party_id: NonEmptyStr | None = None
  excerpt: Annotated[str, Field(max_length=CITATION_EXCERPT_MAX_CHARS)]
  relation: EvidenceRelation
  publication_date: date | None = None
  document_version: str | None = None
  origin: Literal['local'] = 'local'


class ExternalEvidenceRef(ExternalCitation):
  """An external search result a verdict relies on, under its per-claim
  marker (`W1..Wn`): a snapshot of the debate's stored source (URL,
  title, publisher, publication date, retrieval time, excerpt, kind)."""

  relation: EvidenceRelation

  @classmethod
  def of(  # type: ignore[override]
    cls, marker: str, source: ExternalSource, relation: EvidenceRelation
  ) -> Self:
    base = ExternalCitation.of(marker, source)
    return cls(**base.model_dump(), relation=relation)


def _check_evidence(
  status: VerificationStatus,
  evidence: tuple[EvidenceRef, ...],
  external: tuple[ExternalEvidenceRef, ...] = (),
) -> None:
  relations = {e.relation for e in evidence} | {e.relation for e in external}
  if status is VerificationStatus.SUPPORTED and (
    EvidenceRelation.SUPPORTS not in relations
  ):
    raise ValueError('a supported verdict needs supporting evidence')
  if status is VerificationStatus.CONTRADICTED and (
    EvidenceRelation.CONTRADICTS not in relations
  ):
    raise ValueError('a contradicted verdict needs contradicting evidence')
  if status is VerificationStatus.NOT_VERIFIABLE and (evidence or external):
    raise ValueError('a not_verifiable verdict carries no evidence')


class ClaimVerdict(BaseModel):
  """Assessment of one claim. `from_cache` marks a reused verdict;
  `cache_key` is `None` for deterministic `not_verifiable` verdicts.
  `flags` are deterministic review flags (see `VerdictFlag`)."""

  model_config = ConfigDict(frozen=True)

  claim_id: NonEmptyStr
  status: VerificationStatus
  explanation: Annotated[str, Field(max_length=EXPLANATION_MAX_CHARS)]
  uncertainty: Uncertainty
  evidence: tuple[EvidenceRef, ...] = ()
  external_evidence: tuple[ExternalEvidenceRef, ...] = ()
  flags: tuple[VerdictFlag, ...] = ()
  model: str | None = None
  cache_key: str | None = None
  from_cache: bool = False
  verified_at: UtcDatetime = Field(default_factory=utc_now)

  @model_validator(mode='after')
  def _consistent(self) -> Self:
    _check_evidence(self.status, self.evidence, self.external_evidence)
    return self


class CachedVerdict(BaseModel):
  """A verifier outcome reusable for the same claim, model, prompt and
  evidence (see the cache key in the fact checker)."""

  model_config = ConfigDict(frozen=True)

  cache_key: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
  status: VerificationStatus
  explanation: Annotated[str, Field(max_length=EXPLANATION_MAX_CHARS)]
  uncertainty: Uncertainty
  evidence: tuple[EvidenceRef, ...] = ()
  flags: tuple[VerdictFlag, ...] = ()
  model: NonEmptyStr
  created_at: UtcDatetime = Field(default_factory=utc_now)

  @model_validator(mode='after')
  def _consistent(self) -> Self:
    _check_evidence(self.status, self.evidence)
    return self


class VerifiedClaim(BaseModel):
  """A claim with its verdict; `verdict` is `None` when the verifier
  returned none for it.

  `ref` is its short reference (`V-xxxxxx`), assigned by the repository
  over the whole debate (defaults to `claim_ref(claim.id)`).
  `resolution` and its fields track a `contradicted` claim's explicit
  correction (see `ClaimResolution`).
  """

  model_config = ConfigDict(frozen=True)

  claim: Claim
  verdict: ClaimVerdict | None = None
  ref: Annotated[str, Field(pattern=r'^V-[0-9a-f]{6,64}$')] = ''
  resolution: ClaimResolution = ClaimResolution.OPEN
  resolved_by_intervention_id: str | None = None
  resolved_at: UtcDatetime | None = None

  @model_validator(mode='before')
  @classmethod
  def _default_ref(cls, data: Any) -> Any:
    if isinstance(data, dict) and not data.get('ref'):
      claim = data.get('claim')
      claim_id = claim.id if isinstance(claim, Claim) else None
      if isinstance(claim, dict):
        claim_id = claim.get('id')
      if isinstance(claim_id, str):
        data = {**data, 'ref': claim_ref(claim_id)}
    return data

  @model_validator(mode='after')
  def _same_claim(self) -> Self:
    if self.verdict is not None and self.verdict.claim_id != self.claim.id:
      raise ValueError('the verdict belongs to another claim')
    return self

  @property
  def contradicted(self) -> bool:
    return (
      self.verdict is not None
      and self.verdict.status is VerificationStatus.CONTRADICTED
    )


class InterventionCorrection(BaseModel):
  """An intervention explicitly correcting (`corrected`) or acknowledging
  (`acknowledged`) a contradicted claim of its speaker: the internal
  marker and its natural-language sentence (see
  `orchestration.corrections`). One per intervention and claim."""

  model_config = ConfigDict(frozen=True)

  debate_id: NonEmptyStr
  intervention_id: NonEmptyStr
  claim_id: NonEmptyStr
  ref: Annotated[str, Field(pattern=r'^V-[0-9a-f]{6,64}$')]
  kind: ClaimResolution
  created_at: UtcDatetime = Field(default_factory=utc_now)


class RoundVerification(BaseModel):
  """Fact-check state of one debate round.

  `cost_eur` is the spend of its LLM calls when known (the cost ledger
  holds the detail under purposes `claim_extraction` and `fact_check`),
  summed over every attempt. `attempt` is the number of the latest one
  (1 for the first run, +1 per moderator retry).
  """

  model_config = ConfigDict(frozen=True)

  debate_id: NonEmptyStr
  round_number: RoundNumber
  status: RoundVerificationStatus = RoundVerificationStatus.PENDING
  attempt: Annotated[int, Field(ge=1)] = 1
  model: str | None = None
  error: str | None = None
  claim_count: Annotated[int, Field(ge=0)] = 0
  cost_eur: Annotated[Decimal, Field(ge=0)] | None = None
  started_at: UtcDatetime = Field(default_factory=utc_now)
  completed_at: UtcDatetime | None = None


class VerificationAttempt(BaseModel):
  """One run of a round verification (the first one or a retry).

  `cost_eur` is the spend of this attempt's calls alone; `None` while it
  runs or when a crash cut it off (the ledger still holds those rows)."""

  model_config = ConfigDict(frozen=True)

  debate_id: NonEmptyStr
  round_number: RoundNumber
  attempt: Annotated[int, Field(ge=1)]
  status: RoundVerificationStatus = RoundVerificationStatus.PENDING
  error: str | None = None
  cost_eur: Annotated[Decimal, Field(ge=0)] | None = None
  started_at: UtcDatetime = Field(default_factory=utc_now)
  completed_at: UtcDatetime | None = None
