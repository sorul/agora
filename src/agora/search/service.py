"""External search service: the policy layer every web search goes through.

One `ExternalSearchService` per debate run, sharing the debate's
`BudgetGuard` and cost ledger with the metered LLM client. `search`
enforces, in order:

1. Source policy: the global capability (a real adapter is configured,
   `Settings.search_provider != 'none'`) and the debate's
   `web_search_enabled`; otherwise `ExternalSourceDisabledError`, and
   the adapter refuses again by itself.
2. A bounded query string only (control characters removed, at most
   `max_query_chars`): never conversation history nor document text.
3. Dedup: an equivalent query (`sanitize.query_hash`) of the debate that
   already completed returns its stored sources (`cached=True`), with
   no request and no cost; concurrent equivalent queries share one
   request.
4. Limits per debate and per scope (one intervention or claim), counting
   launched searches, persisted ones included (`SearchLimitError`).
5. Budget: the provider's fixed price per request is reserved on the
   guard before each request (unknown price: `pricing_unavailable`;
   no room: `budget_exhausted`) and written to the ledger as `pending`
   (purpose `search`, model `<provider>/search`, zero tokens) before the
   provider is called; the row is then closed `actual` or, for a failed
   or interrupted request, `incomplete` with the price when the provider
   bills it (`SearchBilling`), else zero.
6. Timeout per request, bounded retries with exponential backoff for
   retryable errors only; a final failure raises the typed error (never
   fabricated results). The caller's `asyncio.CancelledError`
   propagates after the ledger row and the search log are written.
7. URL validation, sanitization and size limits (`normalize`), then
   persistence of the sources and of the search log, apart from the
   document corpus (never added to the RAG index).

Prompts must render the sources with `sanitize.render_untrusted_sources`.
"""

import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from agora.billing.attribution import PURPOSE_SEARCH
from agora.billing.budget import BudgetGuard
from agora.billing.metered import CostObserver, CostUpdate, run_to_completion
from agora.billing.models import AccountingStatus, CostRecord, TokenUsage
from agora.billing.ports import CostRepository
from agora.config import Settings
from agora.knowledge.errors import ExternalSourceDisabledError
from agora.search.disabled import DisabledSearchProvider
from agora.search.errors import (
  SearchCancelledError,
  SearchError,
  SearchLimitError,
  SearchProviderError,
  SearchTimeoutError,
)
from agora.search.fake import FakeSearchProvider
from agora.search.models import (
  RawSearchResult,
  SearchLimits,
  SearchOutcome,
  SearchRecord,
  SearchStatus,
)
from agora.search.normalize import normalize_results
from agora.search.ports import ExternalSourceRepository, SearchProvider
from agora.search.sanitize import clean_query, normalize_query, query_hash
from agora.shared.types import utc_now

__all__ = [
  'PURPOSE_SEARCH',
  'ExternalSearchService',
  'build_search_provider',
]

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
_NO_TOKENS = TokenUsage(prompt_tokens=0, completion_tokens=0)

Sleep = Callable[[float], Awaitable[None]]


def build_search_provider(settings: Settings) -> SearchProvider:
  """The configured adapter: `none` builds only the disabled adapter
  (no code path to the web); `fake` the deterministic fake provider;
  `perplexity` the Perplexity Search API (its key is required by the
  settings)."""
  if settings.search_provider == 'perplexity':
    from agora.search.perplexity import PerplexitySearchProvider

    assert settings.search_api_key is not None
    return PerplexitySearchProvider(
      api_key=settings.search_api_key,
      timeout_seconds=settings.search_timeout_seconds,
    )
  if settings.search_provider == 'fake':
    return FakeSearchProvider(
      price_usd_per_request=settings.search_fake_price_usd_per_request
    )
  return DisabledSearchProvider()


def search_capability_enabled(settings: Settings) -> bool:
  """Whether a search provider is configured (the global capability)."""
  return settings.search_provider != 'none'


class ExternalSearchService:
  """Policy-enforcing search of one debate (see the module docstring)."""

  def __init__(
    self,
    debate_id: str,
    *,
    web_search_enabled: bool,
    provider: SearchProvider,
    limits: SearchLimits,
    budget: BudgetGuard,
    costs: CostRepository,
    sources: ExternalSourceRepository,
    fx_usd_to_eur: Decimal,
    clock: Callable[[], datetime] = utc_now,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Sleep = asyncio.sleep,
    observer: CostObserver | None = None,
    party_domains: Mapping[str, str] | None = None,
  ) -> None:
    self._debate_id = debate_id
    self._web_search_enabled = web_search_enabled
    self._provider = provider
    self._limits = limits
    self._budget = budget
    self._costs = costs
    self._sources = sources
    self._fx = fx_usd_to_eur
    self._clock = clock
    self._monotonic = monotonic
    self._sleep = sleep
    self._observer = observer
    self._party_domains = dict(party_domains or {})
    self._lock = asyncio.Lock()
    self._debate_count: int | None = None
    self._scope_counts: dict[str, int] = {}
    self._cache: dict[str, SearchOutcome] = {}
    self._inflight: dict[str, asyncio.Future[SearchOutcome]] = {}

  @property
  def enabled(self) -> bool:
    """Whether this debate may search (capability and debate flag)."""
    return self._web_search_enabled and self._provider.enabled

  async def search(
    self,
    query: str,
    *,
    agent_id: str,
    scope: str,
    round_number: int = 0,
    intervention_id: str | None = None,
    language: str | None = 'es',
    country: str | None = 'ES',
  ) -> SearchOutcome:
    """Search the web for `query` on behalf of `agent_id`.

    `scope` names the intervention or claim the search serves (the unit
    of `max_per_scope`). Raises `ExternalSourceDisabledError`,
    `SearchLimitError`, `BudgetExceededError`, `SearchTimeoutError`,
    `SearchProviderError` or `SearchCancelledError`; `ValueError` for a
    query without words."""
    if not self.enabled:
      raise ExternalSourceDisabledError(
        'web search is disabled for this debate'
      )
    text = clean_query(query, self._limits.max_query_chars)
    if not normalize_query(text):
      raise ValueError('empty search query')
    key = query_hash(text)
    price = self._provider.billing.price_usd_per_request
    if price is None:
      raise self._budget.pricing_unavailable(self._provider.ledger_model)
    async with self._lock:
      known = await self._known(key)
      if isinstance(known, SearchOutcome):
        return known
      if known is None:
        await self._take_slot(scope)
        future = asyncio.get_running_loop().create_future()
        self._inflight[key] = future
    if known is not None:
      return await _shared(known)
    try:
      outcome = await self._run(
        text,
        key,
        price * self._fx,
        agent_id=agent_id,
        scope=scope,
        round_number=round_number,
        intervention_id=intervention_id,
        language=language,
        country=country,
      )
    except BaseException as error:
      if isinstance(error, asyncio.CancelledError):
        future.cancel()
      else:
        future.set_exception(error)
        future.exception()  # retrieved: waiters re-raise it
      raise
    else:
      self._cache[key] = outcome
      future.set_result(outcome)
      return outcome
    finally:
      del self._inflight[key]

  async def _known(
    self, key: str
  ) -> SearchOutcome | asyncio.Future[SearchOutcome] | None:
    """A completed equivalent search, one in flight, or `None`."""
    if key in self._cache:
      return replace(self._cache[key], cached=True)
    if key in self._inflight:
      return self._inflight[key]
    record = await self._sources.completed_search(self._debate_id, key)
    if record is None:
      return None
    stored = await self._sources.get_sources(
      self._debate_id, list(record.source_ids)
    )
    outcome = SearchOutcome(
      query=record.query,
      sources=tuple(stored),
      cached=False,
      dropped=record.dropped_count,
    )
    self._cache[key] = outcome
    return replace(outcome, cached=True)

  async def _take_slot(self, scope: str) -> None:
    if self._debate_count is None:
      self._debate_count = await self._sources.count_searches(self._debate_id)
    if scope not in self._scope_counts:
      self._scope_counts[scope] = await self._sources.count_searches(
        self._debate_id, scope=scope
      )
    if self._debate_count >= self._limits.max_per_debate:
      raise SearchLimitError('debate', self._limits.max_per_debate)
    if self._scope_counts[scope] >= self._limits.max_per_scope:
      raise SearchLimitError('intervention', self._limits.max_per_scope)
    self._debate_count += 1
    self._scope_counts[scope] += 1

  def _give_back_slot(self, scope: str) -> None:
    if self._debate_count is not None:
      self._debate_count -= 1
    self._scope_counts[scope] -= 1

  async def _run(
    self,
    text: str,
    key: str,
    price_eur: Decimal,
    *,
    agent_id: str,
    scope: str,
    round_number: int,
    intervention_id: str | None,
    language: str | None,
    country: str | None,
  ) -> SearchOutcome:
    log = _Log(self, text, key, scope=scope, agent_id=agent_id)
    attempts = self._limits.max_retries + 1
    for attempt in range(attempts):
      if attempt:
        backoff = self._limits.retry_backoff_seconds * 2 ** (attempt - 1)
        try:
          await self._sleep(backoff)
        except asyncio.CancelledError:
          await run_to_completion(log.write('cancelled', error='cancelled'))
          raise
      try:
        pending = await self._open(
          price_eur,
          agent_id=agent_id,
          round_number=round_number,
          intervention_id=intervention_id,
        )
      except BaseException:
        if attempt == 0:
          self._give_back_slot(scope)  # nothing was launched
        else:
          await run_to_completion(log.write('failed', error='budget_exhausted'))
        raise
      log.cost_call_id = pending.call_id
      started = self._monotonic()
      try:
        async with asyncio.timeout(self._limits.timeout_seconds):
          raw = await self._provider.search(
            text,
            max_results=self._limits.max_results,
            language=language,
            country=country,
          )
      except asyncio.CancelledError:
        await run_to_completion(self._close_interrupted(pending, started))
        await run_to_completion(log.write('cancelled', error='cancelled'))
        raise
      except (TimeoutError, SearchTimeoutError, SearchCancelledError) as exc:
        await run_to_completion(self._close_interrupted(pending, started))
        error: SearchError = (
          exc if isinstance(exc, SearchError) else SearchTimeoutError()
        )
      except SearchProviderError as exc:
        billed = self._provider.billing.bills_failed_requests
        await run_to_completion(
          self._close(pending, started, 'incomplete', billed=billed)
        )
        error = exc
      except Exception as exc:
        # An adapter bug or an unexpected refusal: never retried.
        await run_to_completion(self._close_interrupted(pending, started))
        await run_to_completion(log.write('failed', error=_code(exc)))
        raise
      else:
        await run_to_completion(
          self._close(pending, started, 'actual', billed=True)
        )
        return await run_to_completion(self._complete(raw, text, key, log))
      _log_event(
        'search.request.failed', logging.WARNING, pending, error=error.code
      )
      if not error.retryable or attempt == attempts - 1:
        await run_to_completion(log.write('failed', error=error.code))
        raise error
    raise AssertionError('unreachable')  # pragma: no cover

  async def _complete(
    self, raw: list[RawSearchResult], text: str, key: str, log: '_Log'
  ) -> SearchOutcome:
    sources, dropped = normalize_results(
      raw,
      provider=self._provider.name,
      query_hash=key,
      retrieved_at=self._clock(),
      max_results=self._limits.max_results,
      max_excerpt_chars=self._limits.max_excerpt_chars,
      party_domains=self._party_domains,
    )
    try:
      stored = await self._sources.save_sources(
        sources, debate_id=self._debate_id
      )
    except BaseException:
      # The request was billed: its log row is written all the same.
      try:
        await log.write('failed', error='persistence_failed')
      except Exception as error:
        logger.error(
          'Could not log search %s: %s',
          log.cost_call_id,
          type(error).__name__,
        )
      raise
    await log.write(
      'completed',
      result_count=len(stored),
      dropped_count=dropped,
      source_ids=tuple(s.source_id for s in stored),
    )
    return SearchOutcome(
      query=text, sources=tuple(stored), cached=False, dropped=dropped
    )

  async def _open(
    self,
    price_eur: Decimal,
    *,
    agent_id: str,
    round_number: int,
    intervention_id: str | None,
  ) -> CostRecord:
    """Reserve the price and write the request's `pending` row."""
    self._budget.reserve(price_eur)
    pending = CostRecord(
      call_id=uuid4().hex,
      debate_id=self._debate_id,
      agent_id=agent_id,
      round_number=round_number,
      intervention_id=intervention_id,
      purpose=PURPOSE_SEARCH,
      model=self._provider.ledger_model,
      usage=_NO_TOKENS,
      cost_eur=price_eur,
      accounting_status='pending',
      pricing_source=f'{self._provider.name}_search',
      created_at=self._clock(),
    )
    try:
      await run_to_completion(self._costs.save(pending))
    except BaseException:
      self._budget.release(price_eur)
      raise
    _log_event('search.request.started', logging.DEBUG, pending)
    return pending

  async def _close_interrupted(
    self, pending: CostRecord, started: float
  ) -> None:
    billed = self._provider.billing.bills_interrupted_requests
    await self._close(pending, started, 'incomplete', billed=billed)

  async def _close(
    self,
    pending: CostRecord,
    started: float,
    status: AccountingStatus,
    *,
    billed: bool,
  ) -> None:
    cost = pending.cost_eur if billed else _ZERO
    self._budget.settle(pending.cost_eur, actual=cost)
    record = pending.model_copy(
      update={
        'cost_eur': cost,
        'accounting_status': status,
        'estimated': status != 'actual',
        'latency_ms': max(0, round((self._monotonic() - started) * 1000)),
      }
    )
    try:
      await self._costs.save(record)
    except Exception as error:
      logger.error(
        'Could not record search request %s: %s',
        record.call_id,
        type(error).__name__,
      )
      return
    if status == 'actual':
      _log_event('search.request.completed', logging.INFO, record)
    await self._notify(record)

  async def _notify(self, record: CostRecord) -> None:
    if self._observer is None:
      return
    by_agent = await self._costs.totals_by_agent(record.debate_id)
    update = CostUpdate(
      record=record,
      total_eur=sum(by_agent.values(), _ZERO),
      by_agent=by_agent,
      remaining_eur=self._budget.remaining,
      by_status=await self._costs.totals_by_status(record.debate_id),
    )
    result = self._observer(update)
    if inspect.isawaitable(result):
      await result


class _Log:
  """The search log row of one launched search."""

  def __init__(
    self,
    service: ExternalSearchService,
    query: str,
    key: str,
    *,
    scope: str,
    agent_id: str,
  ) -> None:
    self._service = service
    self._query = query
    self._key = key
    self._scope = scope
    self._agent_id = agent_id
    self.cost_call_id: str | None = None

  async def write(
    self,
    status: SearchStatus,
    *,
    error: str | None = None,
    result_count: int = 0,
    dropped_count: int = 0,
    source_ids: tuple[str, ...] = (),
  ) -> None:
    service = self._service
    await service._sources.add_search(
      SearchRecord(
        debate_id=service._debate_id,
        query=self._query,
        query_hash=self._key,
        scope=self._scope,
        agent_id=self._agent_id,
        provider=service._provider.name,
        status=status,
        result_count=result_count,
        dropped_count=dropped_count,
        source_ids=source_ids,
        cost_call_id=self.cost_call_id,
        error=error,
        created_at=service._clock(),
      )
    )


async def _shared(future: asyncio.Future[SearchOutcome]) -> SearchOutcome:
  """The outcome of an equivalent search in flight. When that search's
  own caller was cancelled, this caller gets `SearchCancelledError`
  (its own cancellation still propagates as `CancelledError`)."""
  try:
    outcome = await asyncio.shield(future)
  except asyncio.CancelledError:
    task = asyncio.current_task()
    if future.cancelled() and (task is None or not task.cancelling()):
      raise SearchCancelledError() from None
    raise
  return replace(outcome, cached=True)


def _code(error: BaseException) -> str:
  return getattr(error, 'code', None) or type(error).__name__


def _log_event(
  event: str, level: int, record: CostRecord, **extra: object
) -> None:
  """Diagnostic fields of a search request; never the query text nor
  any credential."""
  fields: dict[str, object] = {
    'event': event,
    'search_call_id': record.call_id,
    'debate_id': record.debate_id,
    'agent_id': record.agent_id,
    'purpose': record.purpose,
    'model': record.model,
    'cost_eur': str(record.cost_eur),
    'accounting_status': record.accounting_status,
    'latency_ms': record.latency_ms,
    **extra,
  }
  logger.log(level, '%s model=%s', event, record.model, extra=fields)
