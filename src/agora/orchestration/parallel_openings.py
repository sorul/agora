"""Parallel opening statements: planning, budget holds and diagnostics.

When a debate's `parallel_openings` is on and the coordinator picks a
round-1 opening (no moderator directive, pending challenge nor reply
request took priority), every party still owed an opening speaks in one
batch instead of one after the other (see `graph.speak`):

1. Snapshot: the batch's turns are prepared one after the other from the
   same transcript (the rows before the batch's first sequence), with
   their document retrieval done before any LLM call (the local
   embedder and vector store are only ever used by one turn at a time);
   no opener sees another opening of the batch.
2. Budget: each prepared request's worst case is estimated
   (`MeteredLLMClient.estimate`) and the aggregate held on the guard at
   once (`BudgetGuard.reserve_batch`, all or nothing) before any call
   starts. A refusal (or a model without a price) starts nothing: the
   debate goes on with the sequential path, which pauses for budget as
   usual. Each call claims its own hold when it opens and settles it;
   holds left unclaimed are released when the batch ends, however it
   ends.
3. Streams: at most `AGORA_MAX_PARALLEL_LLM_CALLS` stream at once
   (semaphore); each turn has its own live intervention and every
   event it publishes carries its own `intervention_id`.
4. Order: completed openings are persisted strictly in the configured
   opening order (one finishing early waits for the earlier ones), one
   at a time under the run connection's write lock, and their mentions
   and challenges are processed in that order.
5. Failures: an opener whose call fails is announced cancelled (reason
   `execution_failed`), never persisted, and opens later through the
   sequential opening rule (one batch per run: no retry loop). A pause,
   stop or moderator message cancels every call in flight; nothing
   partial is persisted and a resume generates the missing openings.

This module holds the pure parts; the graph runs the batch.
"""

import logging
import time
from collections.abc import Mapping, Sequence
from decimal import Decimal

from agora.billing.budget import BudgetGuard
from agora.billing.metered import BUDGET_HOLD_METADATA, MeteredLLMClient
from agora.llm.ports import LLMClient, LLMRequest
from agora.orchestration.coordinator import CoordinatorState

__all__ = [
  'BUDGET_HOLD_METADATA',
  'BatchHolds',
  'log_batch',
  'opening_batch',
]

logger = logging.getLogger(__name__)


def opening_batch(state: CoordinatorState) -> tuple[str, ...]:
  """The parties still owed a round-1 opening, in the configured order
  (empty outside round 1)."""
  if state.round_number != 1:
    return ()
  return tuple(
    p for p in state.party_ids if state.count(p) == 0 and state.is_eligible(p)
  )


class BatchHolds:
  """The batch's aggregate reservation: one hold per intervention id.

  Without a metered client (nothing enforces a budget) it holds nothing
  and every request is left as it is.
  """

  def __init__(self, guard: BudgetGuard | None) -> None:
    self._guard = guard
    self._keys: list[str] = []
    self.reserved = Decimal('0')

  @classmethod
  def reserve(
    cls, llm: LLMClient, requests: Mapping[str, LLMRequest]
  ) -> 'BatchHolds':
    """Hold the worst case of every request at once, or raise
    `BudgetExceededError` having held nothing."""
    if not isinstance(llm, MeteredLLMClient):
      return cls(None)
    estimates = {key: llm.estimate(r) for key, r in requests.items()}
    holds = cls(llm.budget)
    holds.reserved = llm.budget.reserve_batch(estimates)
    holds._keys = list(estimates)
    return holds

  def claim(self, key: str, request: LLMRequest) -> LLMRequest:
    """`request` set to claim the hold of `key` when it opens."""
    if self._guard is None:
      return request
    metadata = {**request.metadata, BUDGET_HOLD_METADATA: key}
    return request.model_copy(update={'metadata': metadata})

  def release(self) -> Decimal:
    """Give back every hold not claimed; returns the amount."""
    if self._guard is None:
      return Decimal('0')
    released = sum(
      (self._guard.release_hold(k) for k in self._keys), Decimal('0')
    )
    self._keys = []
    return released


def log_batch(
  event: str,
  *,
  debate_id: str,
  party_ids: Sequence[str],
  started: float | None = None,
  **fields: object,
) -> None:
  """Log an `openings.batch_*` event (ids and amounts, never text)."""
  extra: dict[str, object] = {
    'event': event,
    'debate_id': debate_id,
    'party_ids': list(party_ids),
    **fields,
  }
  if started is not None:
    extra['duration_ms'] = round((time.monotonic() - started) * 1000)
  logger.info('Parallel openings: %s', event, extra=extra)
