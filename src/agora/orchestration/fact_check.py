"""Fact-check stage of the debate graph: one verification per round.

After a round ends, `RoundFactCheckStage.run` verifies its interventions
with the `FactChecker` and publishes `round.verified` (see
`agora.verification.report`) once the outcome is persisted:

- `fact_check_enabled = false`: `not_applicable`
  (never checked, no LLM call); the debate continues;
- verified: `completed`; the debate continues;
- invalid verifier output or LLM error: `failed` with the service error
  code;
- source policy refusal or unexpected error: `failed` with
  `external_source_disabled` or `internal_error`;
- longer than `timeout_seconds`: `failed` with error `timeout` (the
  metered client records the cut-off call as `incomplete`);
- budget refusal: `paused` with error `budget`;
- cancellation (stop, shutdown): `cancelled`, then the runner stops it;
- cancellation by a moderator pause (`cancel_as_pause` was called first):
  `paused` with error `moderator_pause`; `resume` later runs a new
  attempt of that round only (its interventions are not regenerated).

A `failed` or `paused` round raises `VerificationAwaitingDecision` after
it is published: the debate does not advance (not even past the last
round) until the moderator retries the verification (`retry`, a new
attempt over the persisted interventions) or continues without it
(`skip`, status `skipped`). A failed or skipped round gives participants
no feedback and is never shown as verified.

Every LLM call goes through the debate's metered client, so it counts
towards the budget and lands in the cost ledger under agent
`fact_checker` and purposes `claim_extraction` / `fact_check` with the
round number; the round's `cost_eur` is the sum of those rows over every
attempt, and each attempt's history row holds its own share. Claims are
only saved by a successful attempt, replacing the round's claims
atomically, so retries never duplicate them.

Each attempt ends with the structured log event `verification.round`
and, with a `TraceRecorder`, a compact `verification` trace event:
status, claims extracted / verifiable / verified, verdict counts by
category, evidence chunk ids, latency, the failure code, cache hits
(verification cache entries, claim-extraction cache), the attempt's
call ids and its cost from the ledger. No claim or passage text.

In the normal flow the stage is idempotent: a round already `completed`,
`cancelled`, `not_applicable` or `skipped` is neither re-verified nor
re-announced, and one already `failed` or `paused` raises the awaiting
signal again without any call.
"""

import asyncio
import logging
import time
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from agora.billing.budget import BudgetExceededError
from agora.billing.ports import CostRepository
from agora.debate.models import Debate, Intervention
from agora.knowledge.cache import RetrievalCache
from agora.knowledge.errors import ExternalSourceDisabledError
from agora.llm.ports import LLMClient, ReasoningEffort
from agora.observability.context import bind_log_context
from agora.observability.trace import TraceRecorder
from agora.orchestration.events import EventSink
from agora.orchestration.grounding import RetrievalProvider
from agora.personas.models import Participant
from agora.shared.types import utc_now
from agora.verification.errors import VerificationFailedError
from agora.verification.models import (
  RoundVerification,
  RoundVerificationStatus,
  VerificationAttempt,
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
  VERIFICATION_PURPOSE,
)
from agora.verification.report import round_report
from agora.verification.service import (
  FactChecker,
  FactCheckSearch,
  RoundDiagnostics,
)

logger = logging.getLogger(__name__)

FACT_CHECK_PURPOSES = frozenset({EXTRACTION_PURPOSE, VERIFICATION_PURPOSE})
EXTERNAL_SOURCE_ERROR = 'external_source_disabled'
INTERNAL_ERROR = 'internal_error'
TIMEOUT_ERROR = 'timeout'
BUDGET_ERROR = 'budget'
PAUSE_ERROR = 'moderator_pause'

_SETTLED = frozenset(
  {
    RoundVerificationStatus.COMPLETED,
    RoundVerificationStatus.CANCELLED,
    RoundVerificationStatus.NOT_APPLICABLE,
    RoundVerificationStatus.SKIPPED,
  }
)
AWAITING_DECISION = frozenset(
  {RoundVerificationStatus.FAILED, RoundVerificationStatus.PAUSED}
)


class VerificationAwaitingDecision(Exception):
  """The round's verification failed or was refused by the budget: the
  debate waits for the moderator to retry it or continue without it.
  `budget` is the refusal when that was the cause."""

  def __init__(
    self,
    round_number: int,
    error: str | None,
    *,
    budget: BudgetExceededError | None = None,
  ) -> None:
    super().__init__(f'round {round_number} verification: {error}')
    self.round_number = round_number
    self.error = error
    self.budget = budget


def fact_check_applies(debate: Debate) -> bool:
  return debate.config.fact_check_enabled


class RoundFactCheckStage:
  """Verifies finished rounds of one debate run (see the module doc)."""

  def __init__(
    self,
    *,
    llm: LLMClient,
    verifications: VerificationRepository,
    documents: DocumentLookup,
    costs: CostRepository,
    sink: EventSink,
    retrieval: RetrievalProvider | None,
    model: str,
    timeout_seconds: float | None = None,
    extraction_max_tokens: int = 1500,
    verification_max_tokens: int = 2000,
    reasoning_effort: ReasoningEffort | None = None,
    extraction_model: str | None = None,
    extraction_cache: ExtractionCache | None = None,
    retrieval_cache: RetrievalCache | None = None,
    trace: TraceRecorder | None = None,
    search: FactCheckSearch | None = None,
    max_searches_per_intervention: int = 2,
    chunks: ChunkLookup | None = None,
  ) -> None:
    self._llm = llm
    self._repo = verifications
    self._documents = documents
    self._costs = costs
    self._sink = sink
    self._retrieval = retrieval
    self._model = model
    self._timeout = timeout_seconds
    # From the fact-check model's profile (see `agora.llm.catalog`).
    self._extraction_tokens = extraction_max_tokens
    self._verification_tokens = verification_max_tokens
    self._reasoning_effort = reasoning_effort
    self._extraction_model = extraction_model
    self._extraction_cache = extraction_cache
    self._retrieval_cache = retrieval_cache
    self._trace = trace
    # The run's web search (`None`: local corpus only, as before).
    self._search = search
    self._max_searches = max_searches_per_intervention
    # Full text of the chunks speakers cited (`KnowledgeRuntime`); `None`
    # looks for them by a search restricted to the cited document.
    self._chunks = chunks
    self._pausing = False

  def cancel_as_pause(self) -> None:
    """The coming cancellation is a moderator pause: an attempt it cuts
    off becomes `paused` (resumable) instead of `cancelled`."""
    self._pausing = True

  @property
  def verifications(self) -> VerificationRepository:
    return self._repo

  async def awaiting_round(self, debate_id: str) -> RoundVerification | None:
    """The latest round verification, when it awaits a decision."""
    rounds = await self._repo.list_rounds(debate_id)
    if not rounds or rounds[-1].status not in AWAITING_DECISION:
      return None
    return rounds[-1]

  async def run(
    self,
    *,
    debate: Debate,
    participants: Sequence[Participant],
    round_number: int,
    interventions: Sequence[Intervention],
  ) -> dict[str, Any] | None:
    """Verify the round and publish it; `None` when it was already
    settled (nothing is called nor published). Raises
    `VerificationAwaitingDecision` when it failed or the budget refused
    it, and re-raises cancellations after recording them."""
    existing = await self._repo.get_round(debate.id, round_number)
    if existing is not None and existing.status in _SETTLED:
      return None
    if existing is not None and existing.status in AWAITING_DECISION:
      raise VerificationAwaitingDecision(round_number, existing.error)
    if not fact_check_applies(debate):
      now = utc_now()
      await self._repo.upsert_round(
        RoundVerification(
          debate_id=debate.id,
          round_number=round_number,
          status=RoundVerificationStatus.NOT_APPLICABLE,
          started_at=now,
          completed_at=now,
        )
      )
      return await self._publish(debate.id, round_number)
    return await self._attempt(
      debate,
      participants,
      round_number,
      interventions,
      attempt=1 if existing is None else existing.attempt,
    )

  async def retry(
    self,
    *,
    debate: Debate,
    participants: Sequence[Participant],
    round_number: int,
    interventions: Sequence[Intervention],
  ) -> dict[str, Any]:
    """Run a new attempt of a `failed` or `paused` round over its
    persisted interventions (see `run` for the outcomes)."""
    existing = await self._require_awaiting(debate.id, round_number)
    return await self._attempt(
      debate,
      participants,
      round_number,
      interventions,
      attempt=existing.attempt + 1,
    )

  async def resume(
    self,
    *,
    debate: Debate,
    participants: Sequence[Participant],
    round_number: int,
    interventions: Sequence[Intervention],
  ) -> dict[str, Any] | None:
    """Continue a resumed debate at a finished round: a verification the
    moderator's pause cut off gets a new attempt; anything else behaves
    like `run` (a settled round is left alone, a missing one is verified,
    a failed one raises `VerificationAwaitingDecision`)."""
    existing = await self._repo.get_round(debate.id, round_number)
    if (
      existing is not None
      and existing.status is RoundVerificationStatus.PAUSED
      and existing.error == PAUSE_ERROR
    ):
      return await self._attempt(
        debate,
        participants,
        round_number,
        interventions,
        attempt=existing.attempt + 1,
      )
    return await self.run(
      debate=debate,
      participants=participants,
      round_number=round_number,
      interventions=interventions,
    )

  async def skip(self, debate_id: str, round_number: int) -> dict[str, Any]:
    """Continue without verifying a `failed` or `paused` round: it
    becomes `skipped` (its error is kept) and is published."""
    existing = await self._require_awaiting(debate_id, round_number)
    await self._repo.upsert_round(
      existing.model_copy(
        update={
          'status': RoundVerificationStatus.SKIPPED,
          'completed_at': utc_now(),
        }
      )
    )
    return await self._publish(debate_id, round_number)

  async def _require_awaiting(
    self, debate_id: str, round_number: int
  ) -> RoundVerification:
    existing = await self._repo.get_round(debate_id, round_number)
    if existing is None or existing.status not in AWAITING_DECISION:
      raise ValueError(f'round {round_number} does not await a decision')
    return existing

  async def _attempt(
    self,
    debate: Debate,
    participants: Sequence[Participant],
    round_number: int,
    interventions: Sequence[Intervention],
    *,
    attempt: int,
  ) -> dict[str, Any]:
    cost_before = await self._round_cost(debate.id, round_number)
    started = RoundVerification(
      debate_id=debate.id,
      round_number=round_number,
      model=self._model,
      attempt=attempt,
    )
    record = VerificationAttempt(
      debate_id=debate.id,
      round_number=round_number,
      attempt=attempt,
      started_at=started.started_at,
    )
    # Stored before any call, so the settled row is always this attempt's.
    await self._repo.upsert_round(started)
    await self._repo.save_attempt(record)
    checker: FactChecker | None = None
    clock = time.perf_counter()

    async def settle(
      status: RoundVerificationStatus,
      *,
      error: str | None = None,
      force: bool = False,
    ) -> dict[str, Any]:
      settled = await self._settle_stored(
        started, record, status, cost_before, error=error, force=force
      )
      await self._diagnose(
        settled,
        RoundDiagnostics() if checker is None else checker.last_diagnostics,
        latency_ms=(time.perf_counter() - clock) * 1000,
      )
      return await self._publish(debate.id, round_number)

    try:
      checker = FactChecker(
        self._llm,
        self._repo,
        self._documents,
        retrieval=self._retrieval,
        model=self._model,
        search=self._search,
        max_searches_per_intervention=self._max_searches,
        extraction_max_tokens=self._extraction_tokens,
        verification_max_tokens=self._verification_tokens,
        reasoning_effort=self._reasoning_effort,
        extraction_model=self._extraction_model,
        extraction_cache=self._extraction_cache,
        retrieval_cache=self._retrieval_cache,
        chunks=self._chunks,
      )
      await asyncio.wait_for(
        checker.verify_round(
          debate_id=debate.id,
          round_number=round_number,
          question=debate.topic,
          interventions=[
            i for i in interventions if i.round_number == round_number
          ],
          participants=participants,
          attempt=attempt,
        ),
        self._timeout,
      )
    except BudgetExceededError as error:
      # The service recorded the round as `paused`.
      await settle(RoundVerificationStatus.PAUSED)
      raise VerificationAwaitingDecision(
        round_number, BUDGET_ERROR, budget=error
      ) from error
    except VerificationFailedError as error:
      # The service recorded the round as `failed` with its error code.
      await settle(RoundVerificationStatus.FAILED)
      raise VerificationAwaitingDecision(round_number, str(error)) from error
    except asyncio.CancelledError:
      if self._pausing:
        await settle(
          RoundVerificationStatus.PAUSED, error=PAUSE_ERROR, force=True
        )
      else:
        await settle(RoundVerificationStatus.CANCELLED, force=True)
      raise
    except TimeoutError as error:
      logger.warning(
        'Debate %s: round %s verification timed out', debate.id, round_number
      )
      await settle(
        RoundVerificationStatus.FAILED, error=TIMEOUT_ERROR, force=True
      )
      raise VerificationAwaitingDecision(round_number, TIMEOUT_ERROR) from error
    except Exception as error:
      code = (
        EXTERNAL_SOURCE_ERROR
        if isinstance(error, ExternalSourceDisabledError)
        else INTERNAL_ERROR
      )
      logger.warning(
        'Debate %s: round %s verification failed (%s)',
        debate.id,
        round_number,
        type(error).__name__,
      )
      await settle(RoundVerificationStatus.FAILED, error=code, force=True)
      raise VerificationAwaitingDecision(round_number, code) from error
    return await settle(RoundVerificationStatus.COMPLETED)

  async def _settle_stored(
    self,
    started: RoundVerification,
    record: VerificationAttempt,
    status: RoundVerificationStatus,
    cost_before: Decimal,
    *,
    error: str | None = None,
    force: bool = False,
  ) -> VerificationAttempt:
    """Store the final status (with the round's cost) over whatever the
    service left, and the attempt's history row with its own cost (also
    returned). Without `force`, the stored status is kept; with it, a row
    the service left `pending` becomes `status`."""
    stored = await self._repo.get_round(started.debate_id, started.round_number)
    current = stored or started
    if force and current.status is RoundVerificationStatus.PENDING:
      current = current.model_copy(
        update={
          'status': status,
          'error': error,
          'completed_at': utc_now(),
        }
      )
    cost = await self._round_cost(started.debate_id, started.round_number)
    await self._repo.upsert_round(current.model_copy(update={'cost_eur': cost}))
    settled = record.model_copy(
      update={
        'status': current.status,
        'error': current.error,
        'cost_eur': cost - cost_before,
        'completed_at': current.completed_at or utc_now(),
      }
    )
    await self._repo.save_attempt(settled)
    return settled

  async def _diagnose(
    self,
    attempt: VerificationAttempt,
    diagnostics: RoundDiagnostics,
    *,
    latency_ms: float,
  ) -> None:
    """`verification.round` log and `verification` trace of an attempt;
    diagnostics never fail the stage."""
    try:
      payload = verification_payload(
        attempt, diagnostics, latency_ms=latency_ms
      )
    except Exception as error:
      logger.warning(
        'Round verification diagnostics unavailable (%s)',
        type(error).__name__,
      )
      return
    with bind_log_context(round_id=attempt.round_number):
      logger.info(
        'Round verification %s: %d claims',
        payload['status'],
        payload['claims_extracted'],
        extra={
          'event': 'verification.round',
          'debate_id': attempt.debate_id,
          **payload,
        },
      )
    if self._trace is not None:
      await self._trace.record(
        attempt.debate_id,
        'verification',
        round_number=attempt.round_number,
        agent_id=FACT_CHECKER_AGENT_ID,
        payload=payload,
      )

  async def _round_cost(self, debate_id: str, round_number: int) -> Decimal:
    """Sum of the ledger rows of this round's fact-checker calls."""
    records = await self._costs.list_for_debate(debate_id)
    return sum(
      (
        r.cost_eur
        for r in records
        if r.agent_id == FACT_CHECKER_AGENT_ID
        and r.purpose in FACT_CHECK_PURPOSES
        and r.round_number == round_number
      ),
      Decimal('0'),
    )

  async def _publish(self, debate_id: str, round_number: int) -> dict[str, Any]:
    """Publish the persisted state, so the event equals the stored view."""
    verification = await self._repo.get_round(debate_id, round_number)
    if verification is None:  # pragma: no cover - written just before
      raise RuntimeError('round verification was not stored')
    claims: list[VerifiedClaim] = await self._repo.list_claims(
      debate_id, round_number=round_number
    )
    attempts = await self._repo.list_attempts(
      debate_id, round_number=round_number
    )
    payload = round_report(verification, claims, attempts)
    await self._sink.publish('round.verified', debate_id, payload)
    return payload


DIAGNOSTIC_EVIDENCE_IDS = 20


def verification_payload(
  attempt: VerificationAttempt,
  diagnostics: RoundDiagnostics,
  *,
  latency_ms: float,
) -> dict[str, Any]:
  """Compact diagnostics of one attempt (its cost is the attempt's
  share of the ledger): counts and ids, never text."""
  return {
    'attempt': attempt.attempt,
    'status': attempt.status.value,
    'error': attempt.error,
    'claims_extracted': diagnostics.claims_extracted,
    'claims_verifiable': diagnostics.claims_verifiable,
    'claims_verified': diagnostics.claims_verified,
    'verdicts': dict(sorted(diagnostics.verdicts.items())),
    'evidence_ids': diagnostics.evidence_chunk_ids[:DIAGNOSTIC_EVIDENCE_IDS],
    'verification_cache_hits': diagnostics.verification_cache_hits,
    'extraction_cache_hit': diagnostics.extraction_cache_hit,
    'claims_deduplicated': diagnostics.claims_deduplicated,
    'claims_equivalent_to_earlier': (diagnostics.claims_equivalent_to_earlier),
    'cited_passages': diagnostics.cited_passages,
    'llm_calls': len(diagnostics.llm_call_ids),
    'llm_call_ids': list(diagnostics.llm_call_ids),
    'latency_ms': round(latency_ms, 1),
    'cost_eur': None if attempt.cost_eur is None else str(attempt.cost_eur),
    # Web search debates only (no key otherwise: the local-only payload
    # is unchanged).
    **(
      {
        'web_searches': diagnostics.web_searches,
        'web_search_failures': list(diagnostics.web_search_failures),
        'external_source_ids': diagnostics.external_source_ids[
          :DIAGNOSTIC_EVIDENCE_IDS
        ],
      }
      if diagnostics.web_search
      else {}
    ),
  }
