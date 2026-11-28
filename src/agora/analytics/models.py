"""Analytics read models. Money is `Decimal`, in euros."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class UsageTotals:
  """LLM usage of a set of ledger rows (one row per call).

  `reported_*` sums the rows whose usage the provider reported
  (`accounting_status = 'actual'`), priced with Agora's price table;
  they are `None` when no row reported usage, never a guess.
  `estimated_*` sums the other rows (`estimated`, `incomplete`,
  `pending`): Agora's worst case or conservative estimate.
  `failed_or_cancelled_calls` counts `incomplete` rows (cancelled,
  failed, timed out, closed early or cut by a crash). Their end reason
  (migration 30, `agora.billing.models.CallEndReason`) tells them apart:
  `cancelled_calls` were stopped on purpose (a gap web-search retry, the
  word limit, the moderator; expected, never errors), `failed_calls`
  failed or were cut by a crash; `incomplete` rows stored before the
  end reason existed are in neither. `end_reasons` counts the rows per
  end reason (`unknown` for rows without one). `avg_latency_ms` ignores
  rows without a latency.
  """

  calls: int = 0
  reported_calls: int = 0
  calls_without_reported_usage: int = 0
  failed_or_cancelled_calls: int = 0
  pending_calls: int = 0
  cost_eur: Decimal = Decimal('0')
  reported_cost_eur: Decimal | None = None
  estimated_cost_eur: Decimal = Decimal('0')
  reported_input_tokens: int | None = None
  reported_output_tokens: int | None = None
  estimated_input_tokens: int = 0
  estimated_output_tokens: int = 0
  avg_latency_ms: float | None = None
  failed_calls: int = 0
  cancelled_calls: int = 0
  end_reasons: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderSearchUsage:
  provider: str
  requests: int
  cost_eur: Decimal


@dataclass(frozen=True)
class SearchUsage:
  """External web search requests (ledger purpose `search`): one row
  per provider request, priced per request and without tokens, so they
  are never counted as LLM calls. `failed_or_cancelled_requests` counts
  `incomplete` rows (their cost follows the provider's billing)."""

  requests: int = 0
  failed_or_cancelled_requests: int = 0
  pending_requests: int = 0
  cost_eur: Decimal = Decimal('0')
  by_provider: tuple[ProviderSearchUsage, ...] = ()


@dataclass(frozen=True)
class KeyedUsage:
  """Usage of one group (role, party, round, or provider and model)."""

  key: str
  usage: UsageTotals
  provider: str | None = None


@dataclass(frozen=True)
class RoundSpan:
  """First round start and last round end of a debate (`None` when no
  round has ended)."""

  debate_id: str
  status: str
  started_at: datetime | None
  ended_at: datetime | None

  @property
  def duration_seconds(self) -> float | None:
    if self.started_at is None or self.ended_at is None:
      return None
    return max(0.0, (self.ended_at - self.started_at).total_seconds())


@dataclass(frozen=True)
class RetrievalMetrics:
  """RAG retrieval of one debate: `queries`, latency, passages and empty
  results from the durable retrieval log; cache lookups and hits from
  the (fail-safe) trace. Rates are `None` without a denominator."""

  queries: int = 0
  avg_latency_ms: float | None = None
  passages_retrieved: int = 0
  queries_without_results: int = 0
  cache_lookups: int = 0
  cache_hits: int = 0
  cache_hit_rate: float | None = None


@dataclass(frozen=True)
class VerificationMetrics:
  """Fact-check verdicts traced and how many the verification cache
  served (`cache_hit_rate = cache_hits / verdicts`)."""

  attempts: int = 0
  verdicts: int = 0
  cache_hits: int = 0
  cache_hit_rate: float | None = None
  extraction_cache_hits: int = 0


@dataclass(frozen=True)
class CoordinationMetrics:
  """Speaker selections (trace), repetition flags and memory summaries."""

  deterministic_selections: int = 0
  llm_assisted_selections: int = 0
  llm_fallbacks: int = 0
  repetition_events: int = 0
  repetition_by_kind: dict[str, int] = field(default_factory=dict)
  summaries_valid: int = 0
  summaries_rejected: int = 0
  interventions: int = 0
  interventions_per_summary: float | None = None


@dataclass(frozen=True)
class TraceCounters:
  """Counts read from a debate's diagnostic trace (fail-safe: lost
  events are not counted). `verdicts` sums `claims_verified` of the
  `verification` events; selections come from `speaker_selected`."""

  retrieval_lookups: int = 0
  retrieval_cache_hits: int = 0
  verification_attempts: int = 0
  verdicts: int = 0
  verification_cache_hits: int = 0
  extraction_cache_hits: int = 0
  selections: int = 0
  llm_assisted_selections: int = 0
  llm_fallbacks: int = 0


@dataclass(frozen=True)
class Unavailable:
  """A requested metric without a persisted source."""

  metric: str
  reason: str


PROVIDER_BILLED = Unavailable(
  'provider_billed_cost',
  'Provider invoices are not persisted; reported costs price the'
  " provider-reported tokens with Agora's price table.",
)
FAILED_VS_CANCELLED = Unavailable(
  'failed_vs_cancelled_split',
  'The ledger records failed, cancelled and timed-out calls with one'
  " status ('incomplete'); see failed_or_cancelled_calls.",
)


@dataclass(frozen=True)
class GlobalAnalytics:
  usage: UsageTotals
  debates: int
  completed_debates: int
  avg_cost_per_completed_debate_eur: Decimal | None
  avg_duration_seconds: float | None
  completed_debates_without_duration: int
  by_model: tuple[KeyedUsage, ...]
  by_role: tuple[KeyedUsage, ...]
  search: SearchUsage = SearchUsage()
  total_cost_eur: Decimal = Decimal('0')
  unavailable: tuple[Unavailable, ...] = (
    PROVIDER_BILLED,
    FAILED_VS_CANCELLED,
  )


@dataclass(frozen=True)
class DebateAnalytics:
  debate_id: str
  status: str
  duration_seconds: float | None
  usage: UsageTotals
  by_party: tuple[KeyedUsage, ...]
  by_role: tuple[KeyedUsage, ...]
  by_round: tuple[KeyedUsage, ...]
  retrieval: RetrievalMetrics
  verification: VerificationMetrics
  coordination: CoordinationMetrics
  search: SearchUsage = SearchUsage()
  total_cost_eur: Decimal = Decimal('0')
  unavailable: tuple[Unavailable, ...] = (
    PROVIDER_BILLED,
    FAILED_VS_CANCELLED,
  )
