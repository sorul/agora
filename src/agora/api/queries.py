"""Read models assembled from the repositories for REST and WebSocket."""

from decimal import Decimal

import aiosqlite

from agora.api.schemas import (
  BudgetChangeOut,
  ChallengeOut,
  CostsOut,
  DebateDetailOut,
  DebateOut,
  DirectedQuestionOut,
  InterventionOut,
  PartyOut,
  RoundOut,
  RoundVerificationOut,
)
from agora.debate.moderation import current_topic
from agora.persistence.sqlite.budget_repository import SqliteBudgetRepository
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
)
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.question_repository import (
  SqliteDirectedQuestionRepository,
)
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import (
  InterventionCorrection,
  VerificationAttempt,
  VerifiedClaim,
)


async def load_debate_detail(
  conn: aiosqlite.Connection,
  debate_id: str,
  *,
  live_committed_eur: Decimal | None = None,
  max_budget_cap_eur: Decimal | None = None,
) -> DebateDetailOut | None:
  """`live_committed_eur`: the live run's committed amount, if any (see
  `DebateRunner.committed_eur`); `max_budget_cap_eur`: the server cap.
  Both only feed `costs`."""
  debate = await SqliteDebateRepository(conn).get(debate_id)
  if debate is None:
    return None
  participants = await SqlitePersonaRepository(conn).list_participants_for(
    debate.party_ids
  )
  rounds = await SqliteRoundRepository(conn).list_rounds(debate_id)
  interventions = await SqliteDebateRepository(conn).list_interventions(
    debate_id
  )
  costs = SqliteCostRepository(conn)
  by_agent = await costs.totals_by_agent(debate_id)
  by_status = await costs.totals_by_status(debate_id)
  verifications = SqliteVerificationRepository(conn)
  claims: dict[int, list[VerifiedClaim]] = {}
  for item in await verifications.list_claims(debate_id):
    claims.setdefault(item.claim.round_number, []).append(item)
  corrections: dict[str, list[InterventionCorrection]] = {}
  for correction in await verifications.list_corrections(debate_id):
    corrections.setdefault(correction.intervention_id, []).append(correction)
  attempts: dict[int, list[VerificationAttempt]] = {}
  for attempt in await verifications.list_attempts(debate_id):
    attempts.setdefault(attempt.round_number, []).append(attempt)
  return DebateDetailOut(
    debate=DebateOut.of(debate),
    participants=[PartyOut.of(p) for p in participants],
    rounds=[RoundOut.of(r) for r in rounds],
    interventions=[
      InterventionOut.of(i, corrections.get(i.id, ())) for i in interventions
    ],
    costs=CostsOut.of(
      by_agent,
      debate.config.max_cost_eur,
      by_status,
      live_committed_eur=live_committed_eur,
      max_budget_cap_eur=max_budget_cap_eur,
    ),
    verifications=[
      RoundVerificationOut.of(
        v, claims.get(v.round_number, ()), attempts.get(v.round_number, ())
      )
      for v in await verifications.list_rounds(debate_id)
    ],
    current_topic=current_topic(debate.topic, interventions),
    budget_changes=[
      BudgetChangeOut.of(c)
      for c in await SqliteBudgetRepository(conn).list_changes(debate_id)
    ],
    directed_questions=[
      DirectedQuestionOut.of(q)
      for q in await SqliteDirectedQuestionRepository(conn).list_for_debate(
        debate_id
      )
    ],
  )


async def load_challenges(
  conn: aiosqlite.Connection, debate_id: str
) -> list[ChallengeOut]:
  """The debate's direct challenges, oldest first (empty when none)."""
  return [
    ChallengeOut.of(c)
    for c in await SqliteChallengeRepository(conn).list_for_debate(debate_id)
  ]
