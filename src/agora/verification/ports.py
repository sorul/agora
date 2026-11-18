"""Ports of the verification feature, implemented by outbound adapters."""

from collections.abc import Sequence
from typing import Protocol

from agora.knowledge.models import Document
from agora.verification.models import (
  CachedVerdict,
  Claim,
  ClaimVerdict,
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
    verdicts and evidence. Re-saving a round is idempotent. Raises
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


class DocumentLookup(Protocol):
  """Document metadata (content hash, embedding space) for cache keys."""

  async def get(self, document_id: str) -> Document | None: ...
