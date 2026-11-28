"""Response models of the analytics endpoints (`routes.analytics`).

Amounts are plain decimal strings in euros (see `format_eur`). `usage`
and the per-model, per-party and per-round groups cover LLM calls only;
`search` sums the external web search requests; `by_role` lists every
purpose (`search` included); `total_cost_eur` is both together. Every
`reported_*` figure is `null` when no call of the group reported usage:
missing provider usage is never invented, only counted in
`calls_without_reported_usage`.
"""

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agora.analytics.models import (
  CoordinationMetrics,
  DebateAnalytics,
  GlobalAnalytics,
  KeyedUsage,
  RetrievalMetrics,
  SearchUsage,
  Unavailable,
  UsageTotals,
  VerificationMetrics,
)
from agora.billing.models import format_eur


class _Out(BaseModel):
  model_config = ConfigDict(frozen=True)


def _eur(value: Decimal | None) -> str | None:
  return None if value is None else format_eur(value)


class UsageOut(_Out):
  """LLM usage of a set of calls (see `agora.analytics.UsageTotals`):
  `cost_eur = reported_cost_eur + estimated_cost_eur`. `failed_calls`
  and `cancelled_calls` split the failed-or-cancelled ones by end reason
  (cancellations are expected, never errors); `end_reasons` counts the
  calls per end reason."""

  calls: int
  reported_calls: int
  calls_without_reported_usage: int
  failed_or_cancelled_calls: int
  pending_calls: int
  cost_eur: str
  reported_cost_eur: str | None
  estimated_cost_eur: str
  reported_input_tokens: int | None
  reported_output_tokens: int | None
  estimated_input_tokens: int
  estimated_output_tokens: int
  avg_latency_ms: float | None
  failed_calls: int = 0
  cancelled_calls: int = 0
  end_reasons: dict[str, int] = Field(default_factory=dict)

  @classmethod
  def of(cls, usage: UsageTotals) -> 'UsageOut':
    return cls(**cls._fields(usage))

  @staticmethod
  def _fields(usage: UsageTotals) -> dict[str, Any]:
    return {
      **usage.__dict__,
      'cost_eur': format_eur(usage.cost_eur),
      'reported_cost_eur': _eur(usage.reported_cost_eur),
      'estimated_cost_eur': format_eur(usage.estimated_cost_eur),
    }


class RoleUsageOut(UsageOut):
  """Usage of one system role (the call `purpose`: `intervention`,
  `coordination`, `summary`, `claim_extraction`, `fact_check`, …)."""

  role: str

  @classmethod
  def of_group(cls, group: KeyedUsage) -> 'RoleUsageOut':
    return cls(role=group.key, **cls._fields(group.usage))


class PartyUsageOut(UsageOut):
  """Usage of one party's spokesperson (every purpose it called)."""

  party_id: str

  @classmethod
  def of_group(cls, group: KeyedUsage) -> 'PartyUsageOut':
    return cls(party_id=group.key, **cls._fields(group.usage))


class RoundUsageOut(UsageOut):
  round_number: int

  @classmethod
  def of_group(cls, group: KeyedUsage) -> 'RoundUsageOut':
    return cls(round_number=int(group.key), **cls._fields(group.usage))


class ModelUsageOut(UsageOut):
  """Usage of one model; `provider` is its LiteLLM prefix (`unknown`
  when the id has none)."""

  provider: str
  model: str

  @classmethod
  def of_group(cls, group: KeyedUsage) -> 'ModelUsageOut':
    return cls(
      provider=group.provider or 'unknown',
      model=group.key,
      **cls._fields(group.usage),
    )


class ProviderSearchUsageOut(_Out):
  provider: str
  requests: int
  cost_eur: str


class SearchUsageOut(_Out):
  """External web search requests (never counted as LLM calls)."""

  requests: int
  failed_or_cancelled_requests: int
  pending_requests: int
  cost_eur: str
  by_provider: list[ProviderSearchUsageOut]

  @classmethod
  def of(cls, usage: SearchUsage) -> 'SearchUsageOut':
    return cls(
      requests=usage.requests,
      failed_or_cancelled_requests=usage.failed_or_cancelled_requests,
      pending_requests=usage.pending_requests,
      cost_eur=format_eur(usage.cost_eur),
      by_provider=[
        ProviderSearchUsageOut(
          provider=p.provider,
          requests=p.requests,
          cost_eur=format_eur(p.cost_eur),
        )
        for p in usage.by_provider
      ],
    )


class UnavailableOut(_Out):
  """A metric without a persisted source: reported as unavailable, never
  estimated."""

  metric: str
  reason: str

  @classmethod
  def of(cls, item: Unavailable) -> 'UnavailableOut':
    return cls(metric=item.metric, reason=item.reason)


class RetrievalMetricsOut(_Out):
  queries: int
  avg_latency_ms: float | None
  passages_retrieved: int
  queries_without_results: int
  cache_lookups: int
  cache_hits: int
  cache_hit_rate: float | None

  @classmethod
  def of(cls, metrics: RetrievalMetrics) -> 'RetrievalMetricsOut':
    return cls(**metrics.__dict__)


class VerificationMetricsOut(_Out):
  attempts: int
  verdicts: int
  cache_hits: int
  cache_hit_rate: float | None
  extraction_cache_hits: int

  @classmethod
  def of(cls, metrics: VerificationMetrics) -> 'VerificationMetricsOut':
    return cls(**metrics.__dict__)


class CoordinationMetricsOut(_Out):
  deterministic_selections: int
  llm_assisted_selections: int
  llm_fallbacks: int
  repetition_events: int
  repetition_by_kind: dict[str, int]
  summaries_valid: int
  summaries_rejected: int
  interventions: int
  interventions_per_summary: float | None

  @classmethod
  def of(cls, metrics: CoordinationMetrics) -> 'CoordinationMetricsOut':
    return cls(**metrics.__dict__)


class GlobalAnalyticsOut(_Out):
  """`GET /api/analytics`: usage over every debate; averages over the
  completed (`stopped` or legacy `finished`) debates."""

  usage: UsageOut
  debates: int
  completed_debates: int
  avg_cost_per_completed_debate_eur: str | None
  avg_duration_seconds: float | None
  completed_debates_without_duration: int
  by_model: list[ModelUsageOut]
  by_role: list[RoleUsageOut]
  search: SearchUsageOut
  total_cost_eur: str
  unavailable: list[UnavailableOut]

  @classmethod
  def of(cls, data: GlobalAnalytics) -> 'GlobalAnalyticsOut':
    return cls(
      usage=UsageOut.of(data.usage),
      debates=data.debates,
      completed_debates=data.completed_debates,
      avg_cost_per_completed_debate_eur=_eur(
        data.avg_cost_per_completed_debate_eur
      ),
      avg_duration_seconds=data.avg_duration_seconds,
      completed_debates_without_duration=(
        data.completed_debates_without_duration
      ),
      by_model=[ModelUsageOut.of_group(g) for g in data.by_model],
      by_role=[RoleUsageOut.of_group(g) for g in data.by_role],
      search=SearchUsageOut.of(data.search),
      total_cost_eur=format_eur(data.total_cost_eur),
      unavailable=[UnavailableOut.of(u) for u in data.unavailable],
    )


class DebateAnalyticsOut(_Out):
  """`GET /api/debates/{id}/analytics`."""

  debate_id: str
  status: str
  duration_seconds: float | None
  usage: UsageOut
  by_party: list[PartyUsageOut]
  by_role: list[RoleUsageOut]
  by_round: list[RoundUsageOut]
  retrieval: RetrievalMetricsOut
  verification: VerificationMetricsOut
  coordination: CoordinationMetricsOut
  search: SearchUsageOut
  total_cost_eur: str
  unavailable: list[UnavailableOut]

  @classmethod
  def of(cls, data: DebateAnalytics) -> 'DebateAnalyticsOut':
    return cls(
      debate_id=data.debate_id,
      status=data.status,
      duration_seconds=data.duration_seconds,
      usage=UsageOut.of(data.usage),
      by_party=[PartyUsageOut.of_group(g) for g in data.by_party],
      by_role=[RoleUsageOut.of_group(g) for g in data.by_role],
      by_round=[RoundUsageOut.of_group(g) for g in data.by_round],
      retrieval=RetrievalMetricsOut.of(data.retrieval),
      verification=VerificationMetricsOut.of(data.verification),
      coordination=CoordinationMetricsOut.of(data.coordination),
      search=SearchUsageOut.of(data.search),
      total_cost_eur=format_eur(data.total_cost_eur),
      unavailable=[UnavailableOut.of(u) for u in data.unavailable],
    )
