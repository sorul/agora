"""Ports of the verification feature, implemented by outbound adapters."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from agora.knowledge.models import Chunk, Document
from agora.verification.models import (
  CachedVerdict,
  Claim,
  ClaimResolution,
  ClaimVerdict,
  InterventionCorrection,
  RoundVerification,
  VerificationAttempt,
  VerifiedClaim,
)


class VerificationRepository(Protocol):
  """Persistence of round verifications, claims, verdicts and the cache.

  Writes raise `DebateNotFoundError` when the debate (or, for
  `save_round`, an intervention a claim references) does not exist.
  """

  async def upsert_round(self, verification: RoundVerification) -> None:
    """Insert or replace the state row of that round (claims untouched)."""
    ...

  async def save_round(
    self,
    verification: RoundVerification,
    claims: Sequence[Claim],
    verdicts: Sequence[ClaimVerdict],
  ) -> None:
    """Atomically store the round state and replace all its claims,
    verdicts and evidence. Re-saving a round is idempotent and keeps the
    resolution of a claim that is still contradicted. Raises
    `ValueError` when a verdict references a claim not in `claims` or a
    claim belongs to another round."""
    ...

  async def get_round(
    self, debate_id: str, round_number: int
  ) -> RoundVerification | None: ...

  async def list_rounds(self, debate_id: str) -> list[RoundVerification]:
    """Ordered by round number."""
    ...

  async def list_claims(
    self, debate_id: str, *, round_number: int | None = None
  ) -> list[VerifiedClaim]:
    """Ordered by round, then extraction order."""
    ...

  async def list_feedback_candidates(
    self, debate_id: str, *, before_round: int
  ) -> list[VerifiedClaim]:
    """`contradicted` and `insufficient_evidence` claims of the rounds
    before `before_round` whose verification is `completed` (no other
    round status contributes), ordered by round, then extraction order."""
    ...

  async def resolve_claim(
    self,
    claim_id: str,
    resolution: ClaimResolution,
    *,
    intervention_id: str,
    resolved_at: datetime,
  ) -> VerifiedClaim | None:
    """Move a `contradicted` claim forward (`open` → `acknowledged` →
    `corrected`, never back); the updated claim, or `None` when nothing
    changed."""
    ...

  async def apply_correction(
    self,
    claim_id: str,
    resolution: ClaimResolution,
    *,
    intervention_id: str,
    ref: str,
    resolved_at: datetime,
  ) -> VerifiedClaim | None:
    """Record that the intervention corrects/acknowledges a
    `contradicted` claim (one row per intervention and claim) and move
    the claim forward like `resolve_claim`, in one transaction; the
    updated claim, or `None` when its resolution did not change. Nothing
    is recorded for a claim that is unknown or not contradicted."""
    ...

  async def record_correction(
    self,
    claim_id: str,
    resolution: ClaimResolution,
    *,
    intervention_id: str,
    ref: str,
    resolved_at: datetime,
  ) -> bool:
    """Like `apply_correction`, without committing: only inside a
    caller-owned `UnitOfWork.transaction`; whether the claim's
    resolution moved."""
    ...

  async def list_corrections(
    self, debate_id: str
  ) -> list[InterventionCorrection]:
    """The debate's correction relationships, in insertion order."""
    ...

  async def save_attempt(self, attempt: VerificationAttempt) -> None:
    """Insert or replace the history row of that attempt."""
    ...

  async def list_attempts(
    self, debate_id: str, *, round_number: int | None = None
  ) -> list[VerificationAttempt]:
    """Ordered by round, then attempt."""
    ...

  async def get_cached(self, cache_key: str) -> CachedVerdict | None: ...

  async def put_cached(self, entry: CachedVerdict) -> None:
    """Insert or replace the entry with the same key."""
    ...


class ExtractionCache(Protocol):
  """Raw claim-extraction replies keyed by a hash of the exact prompt.

  Only replies that parsed are stored; the deterministic acceptance
  rules always run again on a cached reply.
  """

  async def get_cached_extraction(self, cache_key: str) -> str | None: ...

  async def put_cached_extraction(
    self, cache_key: str, output: str, *, model: str
  ) -> None:
    """Insert or replace the entry with the same key."""
    ...


class DocumentLookup(Protocol):
  """Document metadata from SQLite: content hash and embedding space for
  cache keys, temporal metadata and source versions for verdicts."""

  async def get(self, document_id: str) -> Document | None: ...

  async def list_documents(self) -> list[Document]:
    """All stored documents (to find other versions of a source)."""
    ...


class ChunkLookup(Protocol):
  """A stored chunk by id (`KnowledgeRuntime.get_chunk`): the full text
  of a passage a speaker cited, for the fact-checker's evidence."""

  async def get_chunk(self, chunk_id: str) -> Chunk | None: ...
