"""Analytics computed from persisted records (no LLM call, no write).

Accounting semantics follow the write-ahead ledger (`agora.billing`):
each LLM call owns exactly one `cost_records` row, updated in place from
`pending` to its final status, so summing rows never double counts a
call. Budget holds and reservations live only in `BudgetGuard` memory
and are never added; a retry is a new call with its own row; a cache
hit makes no call and has no row. Failed and cancelled calls keep the
estimate they were settled with.

External web search requests share the ledger (purpose `search`, zero
tokens, priced per request) but are not LLM calls: `usage`, `by_model`,
`by_party` and `by_round` cover LLM calls only, `search` sums the search
requests, `by_role` shows every purpose (`search` included) and
`total_cost_eur` is LLM plus search, the spend the debate budget holds.
"""

from collections.abc import Callable, Iterable
from decimal import ROUND_HALF_UP, Decimal

from agora.analytics.models import (
  CoordinationMetrics,
  DebateAnalytics,
  GlobalAnalytics,
  KeyedUsage,
  ProviderSearchUsage,
  RetrievalMetrics,
  RoundSpan,
  SearchUsage,
  TraceCounters,
  UsageTotals,
  VerificationMetrics,
)
from agora.analytics.ports import AnalyticsReader
from agora.billing.attribution import PURPOSE_SEARCH, is_system_agent
from agora.billing.models import CostRecord
from agora.debate.errors import DebateNotFoundError
from agora.knowledge.models import RetrievalLogEntry
from agora.observability.llm import provider_of

# D2: a debate is completed once the moderator stops it (`stopped`);
# `finished` is the legacy terminal status.
COMPLETED_STATUSES = frozenset({'stopped', 'finished'})
_AVERAGE_EUR = Decimal('1e-8')


def summarize(records: Iterable[CostRecord]) -> UsageTotals:
  """Totals of `records` (see `UsageTotals`)."""
  rows = list(records)
  reported = [r for r in rows if r.accounting_status == 'actual']
  others = [r for r in rows if r.accounting_status != 'actual']
  latencies = [r.latency_ms for r in rows if r.latency_ms is not None]
  zero = Decimal('0')
  return UsageTotals(
    calls=len(rows),
    reported_calls=len(reported),
    calls_without_reported_usage=len(others),
    failed_or_cancelled_calls=sum(
      r.accounting_status == 'incomplete' for r in rows
    ),
    pending_calls=sum(r.accounting_status == 'pending' for r in rows),
    cost_eur=sum((r.cost_eur for r in rows), zero),
    reported_cost_eur=sum((r.cost_eur for r in reported), zero)
    if reported
    else None,
    estimated_cost_eur=sum((r.cost_eur for r in others), zero),
    reported_input_tokens=sum(r.usage.prompt_tokens for r in reported)
    if reported
    else None,
    reported_output_tokens=sum(r.usage.completion_tokens for r in reported)
    if reported
    else None,
    estimated_input_tokens=sum(r.usage.prompt_tokens for r in others),
    estimated_output_tokens=sum(r.usage.completion_tokens for r in others),
    avg_latency_ms=sum(latencies) / len(latencies) if latencies else None,
    failed_calls=sum(r.outcome == 'failed' for r in rows),
    cancelled_calls=sum(r.outcome == 'cancelled' for r in rows),
    end_reasons=end_reason_counts(rows),
  )


def end_reason_counts(records: Iterable[CostRecord]) -> dict[str, int]:
  """Rows per end reason, sorted by reason (`unknown`: none stored)."""
  counts: dict[str, int] = {}
  for record in records:
    key = record.end_reason or 'unknown'
    counts[key] = counts.get(key, 0) + 1
  return dict(sorted(counts.items()))


def split_search(
  records: Iterable[CostRecord],
) -> tuple[list[CostRecord], list[CostRecord]]:
  """`(llm calls, search requests)` of `records`."""
  llm: list[CostRecord] = []
  search: list[CostRecord] = []
  for record in records:
    (search if record.purpose == PURPOSE_SEARCH else llm).append(record)
  return llm, search


def summarize_search(records: Iterable[CostRecord]) -> SearchUsage:
  """Totals of search request rows (see `SearchUsage`)."""
  rows = list(records)
  zero = Decimal('0')
  providers: dict[str, list[CostRecord]] = {}
  for row in rows:
    providers.setdefault(provider_of(row.model), []).append(row)
  return SearchUsage(
    requests=len(rows),
    failed_or_cancelled_requests=sum(
      r.accounting_status == 'incomplete' for r in rows
    ),
    pending_requests=sum(r.accounting_status == 'pending' for r in rows),
    cost_eur=sum((r.cost_eur for r in rows), zero),
    by_provider=tuple(
      ProviderSearchUsage(
        provider=name,
        requests=len(group),
        cost_eur=sum((r.cost_eur for r in group), zero),
      )
      for name, group in sorted(providers.items())
    ),
  )


def _total(records: Iterable[CostRecord]) -> Decimal:
  return sum((r.cost_eur for r in records), Decimal('0'))


def group_usage(
  records: Iterable[CostRecord], key: Callable[[CostRecord], str]
) -> tuple[KeyedUsage, ...]:
  """Usage per `key`, sorted by key."""
  groups: dict[str, list[CostRecord]] = {}
  for record in records:
    groups.setdefault(key(record), []).append(record)
  return tuple(KeyedUsage(k, summarize(groups[k])) for k in sorted(groups))


def _by_model(records: list[CostRecord]) -> tuple[KeyedUsage, ...]:
  return tuple(
    KeyedUsage(g.key, g.usage, provider=provider_of(g.key))
    for g in group_usage(records, lambda r: r.model)
  )


def _average_eur(total: Decimal, count: int) -> Decimal | None:
  if not count:
    return None
  return (total / count).quantize(_AVERAGE_EUR, rounding=ROUND_HALF_UP)


async def global_analytics(reader: AnalyticsReader) -> GlobalAnalytics:
  """Usage over every debate; per-debate averages over completed ones."""
  records = await reader.cost_records(None)
  llm, searches = split_search(records)
  spans = await reader.round_spans(None)
  completed = [s for s in spans if s.status in COMPLETED_STATUSES]
  completed_ids = {s.debate_id for s in completed}
  completed_cost = sum(
    (r.cost_eur for r in records if r.debate_id in completed_ids),
    Decimal('0'),
  )
  durations = [
    s.duration_seconds for s in completed if s.duration_seconds is not None
  ]
  return GlobalAnalytics(
    usage=summarize(llm),
    debates=len(spans),
    completed_debates=len(completed),
    avg_cost_per_completed_debate_eur=_average_eur(
      completed_cost, len(completed)
    ),
    avg_duration_seconds=sum(durations) / len(durations) if durations else None,
    completed_debates_without_duration=len(completed) - len(durations),
    by_model=_by_model(llm),
    by_role=group_usage(records, lambda r: r.purpose),
    search=summarize_search(searches),
    total_cost_eur=_total(records),
  )


def retrieval_metrics(
  logs: list[RetrievalLogEntry], counters: TraceCounters
) -> RetrievalMetrics:
  lookups, hits = counters.retrieval_lookups, counters.retrieval_cache_hits
  return RetrievalMetrics(
    queries=len(logs),
    avg_latency_ms=sum(e.latency_ms for e in logs) / len(logs)
    if logs
    else None,
    passages_retrieved=sum(e.result_count for e in logs),
    queries_without_results=sum(e.result_count == 0 for e in logs),
    cache_lookups=lookups,
    cache_hits=hits,
    cache_hit_rate=hits / lookups if lookups else None,
  )


def verification_metrics(counters: TraceCounters) -> VerificationMetrics:
  verdicts, hits = counters.verdicts, counters.verification_cache_hits
  return VerificationMetrics(
    attempts=counters.verification_attempts,
    verdicts=verdicts,
    cache_hits=hits,
    cache_hit_rate=hits / verdicts if verdicts else None,
    extraction_cache_hits=counters.extraction_cache_hits,
  )


def coordination_metrics(
  counters: TraceCounters,
  repetitions: dict[str, int],
  summaries: dict[str, int],
  interventions: int,
) -> CoordinationMetrics:
  valid = summaries.get('valid', 0)
  return CoordinationMetrics(
    deterministic_selections=counters.selections
    - counters.llm_assisted_selections,
    llm_assisted_selections=counters.llm_assisted_selections,
    llm_fallbacks=counters.llm_fallbacks,
    repetition_events=sum(repetitions.values()),
    repetition_by_kind=dict(sorted(repetitions.items())),
    summaries_valid=valid,
    summaries_rejected=summaries.get('rejected', 0),
    interventions=interventions,
    interventions_per_summary=interventions / valid if valid else None,
  )


async def debate_analytics(
  reader: AnalyticsReader, debate_id: str
) -> DebateAnalytics:
  """Analytics of one debate; `DebateNotFoundError` when unknown."""
  status = await reader.debate_status(debate_id)
  if status is None:
    raise DebateNotFoundError(debate_id)
  records = await reader.cost_records(debate_id)
  llm, searches = split_search(records)
  spans = await reader.round_spans(debate_id)
  span = spans[0] if spans else RoundSpan(debate_id, status, None, None)
  counters = await reader.trace_counters(debate_id)
  return DebateAnalytics(
    debate_id=debate_id,
    status=status,
    duration_seconds=span.duration_seconds,
    usage=summarize(llm),
    by_party=group_usage(
      (r for r in llm if not is_system_agent(r.agent_id)),
      lambda r: r.agent_id,
    ),
    by_role=group_usage(records, lambda r: r.purpose),
    by_round=tuple(
      sorted(
        group_usage(llm, lambda r: str(r.round_number)),
        key=lambda g: int(g.key),
      )
    ),
    retrieval=retrieval_metrics(
      await reader.retrieval_logs(debate_id), counters
    ),
    verification=verification_metrics(counters),
    coordination=coordination_metrics(
      counters,
      await reader.repetition_kinds(debate_id),
      await reader.summary_statuses(debate_id),
      await reader.intervention_count(debate_id),
    ),
    search=summarize_search(searches),
    total_cost_eur=_total(records),
  )
