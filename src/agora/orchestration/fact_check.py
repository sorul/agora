"""Fact-check stage of the debate graph: one verification per round.

After a round ends, `RoundFactCheckStage.run` verifies its interventions
with the `FactChecker` and publishes `round.verified` (see
`agora.verification.report`) once the outcome is persisted:

- simulation mode or `fact_check_enabled = false`: `not_applicable`
  (never checked, no LLM call); the debate continues;
- verified: `completed`; the debate continues;
- invalid verifier output or LLM error: `failed` with the service error
  code; the debate continues;
- source policy refusal or unexpected error: `failed` with
  `external_source_disabled` or `internal_error`; the debate continues;
- budget refusal: `paused`, then the runner pauses the debate;
- cancellation (stop, shutdown): `cancelled`, then the runner stops it.

A failed round gives participants no feedback and is never shown as
verified. Every LLM call goes through the debate's metered client, so it
counts towards the budget and lands in the cost ledger under agent
`fact_checker` and purposes `claim_extraction` / `fact_check` with the
round number; `cost_eur` is the sum of those rows.

The stage is idempotent: a round already `completed`, `failed`,
`cancelled` or `not_applicable` is neither re-verified nor re-announced.
"""

import asyncio
import logging
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from agora.billing.budget import BudgetExceededError
from agora.billing.ports import CostRepository
from agora.debate.models import Debate, Intervention
from agora.knowledge.errors import ExternalSourceDisabledError
from agora.llm.ports import LLMClient
from agora.orchestration.events import EventSink
from agora.orchestration.grounding import RetrievalProvider
from agora.personas.models import Participant
from agora.shared.types import utc_now
from agora.verification.errors import VerificationFailedError
from agora.verification.models import (
  RoundVerification,
  RoundVerificationStatus,
  VerifiedClaim,
)
from agora.verification.ports import DocumentLookup, VerificationRepository
from agora.verification.prompts import (
  EXTRACTION_PURPOSE,
  FACT_CHECKER_AGENT_ID,
  VERIFICATION_PURPOSE,
)
from agora.verification.report import round_report
from agora.verification.service import FactChecker

logger = logging.getLogger(__name__)

FACT_CHECK_PURPOSES = frozenset({EXTRACTION_PURPOSE, VERIFICATION_PURPOSE})
EXTERNAL_SOURCE_ERROR = 'external_source_disabled'
INTERNAL_ERROR = 'internal_error'

_SETTLED = frozenset(
  {
    RoundVerificationStatus.COMPLETED,
    RoundVerificationStatus.FAILED,
    RoundVerificationStatus.CANCELLED,
    RoundVerificationStatus.NOT_APPLICABLE,
  }
)


def fact_check_applies(debate: Debate) -> bool:
  config = debate.config
  return config.grounding_mode == 'documentary' and config.fact_check_enabled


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
  ) -> None:
    self._llm = llm
    self._repo = verifications
    self._documents = documents
    self._costs = costs
    self._sink = sink
    self._retrieval = retrieval
    self._model = model

  @property
  def verifications(self) -> VerificationRepository:
    return self._repo

  async def run(
    self,
    *,
    debate: Debate,
    participants: Sequence[Participant],
    round_number: int,
    interventions: Sequence[Intervention],
  ) -> dict[str, Any] | None:
    """Verify the round and publish it; `None` when it was already
    settled (nothing is called nor published). Re-raises budget refusals
    and cancellations after recording them."""
    existing = await self._repo.get_round(debate.id, round_number)
    if existing is not None and existing.status in _SETTLED:
      return None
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
    started = RoundVerification(
      debate_id=debate.id, round_number=round_number, model=self._model
    )
    try:
      checker = FactChecker(
        self._llm,
        self._repo,
        self._documents,
        retrieval=self._retrieval,
        model=self._model,
        web_search_enabled=debate.config.web_search_enabled,
      )
      await checker.verify_round(
        debate_id=debate.id,
        round_number=round_number,
        question=debate.topic,
        interventions=[
          i for i in interventions if i.round_number == round_number
        ],
        participants=participants,
        web_search_enabled=debate.config.web_search_enabled,
      )
    except BudgetExceededError:
      # The service recorded the round as `paused`.
      await self._settle_stored(started, RoundVerificationStatus.PAUSED)
      await self._publish(debate.id, round_number)
      raise
    except VerificationFailedError:
      # The service recorded the round as `failed` with its error code.
      await self._settle_stored(started, RoundVerificationStatus.FAILED)
      return await self._publish(debate.id, round_number)
    except asyncio.CancelledError:
      await self._settle_stored(
        started, RoundVerificationStatus.CANCELLED, force=True
      )
      await self._publish(debate.id, round_number)
      raise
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
      await self._settle_stored(
        started, RoundVerificationStatus.FAILED, error=code, force=True
      )
      return await self._publish(debate.id, round_number)
    await self._settle_stored(started, RoundVerificationStatus.COMPLETED)
    return await self._publish(debate.id, round_number)

  async def _settle_stored(
    self,
    started: RoundVerification,
    status: RoundVerificationStatus,
    *,
    error: str | None = None,
    force: bool = False,
  ) -> None:
    """Store the final status (with the round's cost) over whatever the
    service left. Without `force`, the stored status is kept; with it, a
    row the service left `pending` (or never wrote) becomes `status`."""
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
    await self._repo.upsert_round(
      current.model_copy(update={'cost_eur': await self._round_cost(current)})
    )

  async def _round_cost(self, verification: RoundVerification) -> Decimal:
    """Sum of the ledger rows of this round's fact-checker calls."""
    records = await self._costs.list_for_debate(verification.debate_id)
    return sum(
      (
        r.cost_eur
        for r in records
        if r.agent_id == FACT_CHECKER_AGENT_ID
        and r.purpose in FACT_CHECK_PURPOSES
        and r.round_number == verification.round_number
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
    payload = round_report(verification, claims)
    await self._sink.publish('round.verified', debate_id, payload)
    return payload
