"""Read models assembled from the repositories for REST and WebSocket."""

from decimal import Decimal

import aiosqlite
from pydantic import BaseModel, ConfigDict, NonNegativeInt

from agora.api.schemas import (
  AgentUsageOut,
  BudgetChangeOut,
  CacheCountersOut,
  ChallengeOut,
  CoordinatorDecisionOut,
  CostsOut,
  DebateDetailOut,
  DebateDiagnosticsOut,
  DebateOut,
  DiagnosticWarningOut,
  DirectedQuestionOut,
  InterventionOut,
  PartyOut,
  PurposeUsageOut,
  RoundOut,
  RoundVerificationOut,
)
from agora.billing.attribution import PURPOSE_SUMMARY
from agora.billing.models import UsageStats, format_eur
from agora.debate.moderation import current_topic
from agora.debate.repetition import RepetitionFlag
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
from agora.persistence.sqlite.repetition_flag_repository import (
  SqliteRepetitionFlagRepository,
)
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.trace_repository import (
  CacheCounters,
  SqliteTraceRepository,
)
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
  flags: dict[str, list[RepetitionFlag]] = {}
  for flag in await SqliteRepetitionFlagRepository(conn).list_for_debate(
    debate_id
  ):
    flags.setdefault(flag.intervention_id, []).append(flag)
  attempts: dict[int, list[VerificationAttempt]] = {}
  for attempt in await verifications.list_attempts(debate_id):
    attempts.setdefault(attempt.round_number, []).append(attempt)
  return DebateDetailOut(
    debate=DebateOut.of(debate),
    participants=[PartyOut.of(p) for p in participants],
    rounds=[RoundOut.of(r) for r in rounds],
    interventions=[
      InterventionOut.of(i, corrections.get(i.id, ()), flags.get(i.id, ()))
      for i in interventions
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


class PurposeTotals(BaseModel):
  """LLM usage of one purpose over every agent of a debate."""

  model_config = ConfigDict(frozen=True)

  purpose: str
  calls: NonNegativeInt
  prompt_tokens: NonNegativeInt
  completion_tokens: NonNegativeInt
  cost_eur: Decimal


class UsageDiagnostics(BaseModel):
  """Token, cost and cache statistics of one debate, for later analysis
  (the moderator diagnostics view): usage per agent and purpose (role),
  totals per purpose, the memory summarizer's share (`summary`) and the
  retrieval / verification / claim-extraction cache counters."""

  model_config = ConfigDict(frozen=True)

  debate_id: str
  by_agent: tuple[UsageStats, ...]
  by_purpose: tuple[PurposeTotals, ...]
  summary: PurposeTotals
  caches: CacheCounters


async def load_usage_diagnostics(
  conn: aiosqlite.Connection, debate_id: str
) -> UsageDiagnostics:
  """Usage statistics of `debate_id` from the cost ledger and the trace
  (empty for an unknown debate)."""
  by_agent = await SqliteCostRepository(conn).usage_stats(debate_id)
  totals: dict[str, PurposeTotals] = {}
  for row in by_agent:
    known = totals.get(row.purpose)
    totals[row.purpose] = PurposeTotals(
      purpose=row.purpose,
      calls=row.calls + (known.calls if known else 0),
      prompt_tokens=row.prompt_tokens + (known.prompt_tokens if known else 0),
      completion_tokens=row.completion_tokens
      + (known.completion_tokens if known else 0),
      cost_eur=row.cost_eur + (known.cost_eur if known else Decimal('0')),
    )
  summary = totals.get(PURPOSE_SUMMARY) or PurposeTotals(
    purpose=PURPOSE_SUMMARY,
    calls=0,
    prompt_tokens=0,
    completion_tokens=0,
    cost_eur=Decimal('0'),
  )
  return UsageDiagnostics(
    debate_id=debate_id,
    by_agent=tuple(by_agent),
    by_purpose=tuple(totals[p] for p in sorted(totals)),
    summary=summary,
    caches=await SqliteTraceRepository(conn).cache_counters(debate_id),
  )


# Coordinator decisions and warnings returned by `load_diagnostics`.
DIAGNOSTICS_LIMIT = 50


def _purpose_out(totals: PurposeTotals) -> PurposeUsageOut:
  return PurposeUsageOut(
    purpose=totals.purpose,
    calls=totals.calls,
    prompt_tokens=totals.prompt_tokens,
    completion_tokens=totals.completion_tokens,
    cost_eur=format_eur(totals.cost_eur),
  )


async def load_diagnostics(
  conn: aiosqlite.Connection,
  debate_id: str,
  *,
  limit: int = DIAGNOSTICS_LIMIT,
) -> DebateDiagnosticsOut:
  """The moderator diagnostics of `debate_id`: usage statistics (see
  `load_usage_diagnostics`) plus the latest `limit` coordinator
  decisions and warnings from the trace."""
  usage = await load_usage_diagnostics(conn, debate_id)
  traces = SqliteTraceRepository(conn)
  total = PurposeTotals(
    purpose='total',
    calls=sum(p.calls for p in usage.by_purpose),
    prompt_tokens=sum(p.prompt_tokens for p in usage.by_purpose),
    completion_tokens=sum(p.completion_tokens for p in usage.by_purpose),
    cost_eur=sum((p.cost_eur for p in usage.by_purpose), Decimal('0')),
  )
  return DebateDiagnosticsOut(
    debate_id=debate_id,
    usage=[
      AgentUsageOut(
        **row.model_dump(exclude={'cost_eur'}),
        cost_eur=format_eur(row.cost_eur),
      )
      for row in usage.by_agent
    ],
    by_purpose=[_purpose_out(p) for p in usage.by_purpose],
    total=_purpose_out(total),
    caches=CacheCountersOut(**usage.caches.model_dump()),
    decisions=[
      CoordinatorDecisionOut.of(e)
      for e in await traces.list_coordinator_decisions(debate_id, limit=limit)
    ],
    warnings=[
      DiagnosticWarningOut.of(e)
      for e in await traces.list_warnings(debate_id, limit=limit)
    ],
    limit=limit,
  )
