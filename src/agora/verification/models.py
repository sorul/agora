"""Verification domain models: claims, evidence and verdicts.

`VerificationStatus` is the outcome of checking a claim against the local
corpus. It is unrelated to `EvidenceStatus` (citation validation of an
intervention): a valid citation proves a passage was retrieved, not that
a claim is true.

Absence of evidence yields `insufficient_evidence`, never `contradicted`:
a claim is contradicted only when a retrieved passage contradicts it.
Predictions, opinions and rhetoric are always `not_verifiable`.
"""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agora.knowledge.models import CITATION_EXCERPT_MAX_CHARS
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


class RoundVerificationStatus(StrEnum):
  """`not_applicable`: simulation mode or fact-checking disabled; such a
  round was never checked and must not be shown as verified. `skipped`:
  the verification failed and the moderator continued without it; it is
  never shown as verified either (its `error` keeps the last failure)."""

  PENDING = 'pending'
  COMPLETED = 'completed'
  FAILED = 'failed'
  PAUSED = 'paused'
  CANCELLED = 'cancelled'
  NOT_APPLICABLE = 'not_applicable'
  SKIPPED = 'skipped'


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
  marker (`E1..En`)."""

  model_config = ConfigDict(frozen=True)

  marker: EvidenceMarker
  document_id: NonEmptyStr
  chunk_id: NonEmptyStr
  filename: NonEmptyStr
  party_id: NonEmptyStr | None = None
  excerpt: Annotated[str, Field(max_length=CITATION_EXCERPT_MAX_CHARS)]
  relation: EvidenceRelation


def _check_evidence(
  status: VerificationStatus, evidence: tuple[EvidenceRef, ...]
) -> None:
  relations = {e.relation for e in evidence}
  if status is VerificationStatus.SUPPORTED and (
    EvidenceRelation.SUPPORTS not in relations
  ):
    raise ValueError('a supported verdict needs supporting evidence')
  if status is VerificationStatus.CONTRADICTED and (
    EvidenceRelation.CONTRADICTS not in relations
  ):
    raise ValueError('a contradicted verdict needs contradicting evidence')
  if status is VerificationStatus.NOT_VERIFIABLE and evidence:
    raise ValueError('a not_verifiable verdict carries no evidence')


class ClaimVerdict(BaseModel):
  """Assessment of one claim. `from_cache` marks a reused verdict;
  `cache_key` is `None` for deterministic `not_verifiable` verdicts."""

  model_config = ConfigDict(frozen=True)

  claim_id: NonEmptyStr
  status: VerificationStatus
  explanation: Annotated[str, Field(max_length=EXPLANATION_MAX_CHARS)]
  uncertainty: Uncertainty
  evidence: tuple[EvidenceRef, ...] = ()
  model: str | None = None
  cache_key: str | None = None
  from_cache: bool = False
  verified_at: UtcDatetime = Field(default_factory=utc_now)

  @model_validator(mode='after')
  def _consistent(self) -> Self:
    _check_evidence(self.status, self.evidence)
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
  model: NonEmptyStr
  created_at: UtcDatetime = Field(default_factory=utc_now)

  @model_validator(mode='after')
  def _consistent(self) -> Self:
    _check_evidence(self.status, self.evidence)
    return self


class VerifiedClaim(BaseModel):
  """A claim with its verdict; `verdict` is `None` when the verifier
  returned none for it."""

  model_config = ConfigDict(frozen=True)

  claim: Claim
  verdict: ClaimVerdict | None = None

  @model_validator(mode='after')
  def _same_claim(self) -> Self:
    if self.verdict is not None and self.verdict.claim_id != self.claim.id:
      raise ValueError('the verdict belongs to another claim')
    return self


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
