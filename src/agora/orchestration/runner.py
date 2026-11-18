"""Runs debates as background asyncio tasks, independent of any client.

Each running debate owns one task and one SQLite connection of its own.
Repositories commit per statement and roll back on errors, so a connection
shared between concurrent debates could commit or roll back another
debate's half-done work; a private connection per run avoids that, and
SQLite (WAL mode) serializes writes across connections.

Outcomes:

- finished normally: the graph sets status `finished`.
- `stop` of a debate without a task that waits for the moderator
  (`paused`, `awaiting_verification`, `interrupted`, a leftover
  `pausing`): its still-open round is closed as `cancelled` and the
  status becomes `stopped` with reason `moderator_stop`; no task runs.
- cancelled (`stop` or `shutdown`): the live intervention is announced as
  `intervention.cancelled` and its partial text is discarded, the open
  round is closed as `cancelled`, and the status becomes `stopped` with
  reason `moderator_stop` or `server_shutdown`.
- `BudgetExceededError`: status `paused` with reason `budget_exhausted` or
  `pricing_unavailable`, plus an `error` event explaining it in Spanish.
  The open round stays `running` until the moderator resumes or stops.
- `LLMError`: status `failed` with a safe reason such as `llm_timeout`.
- retrieval failures in documentary mode never end a debate: the turn
  just has no evidence (see `orchestration.grounding`).
- a round verification that fails (invalid output, LLM error, source
  policy, timeout, unexpected error) or is refused by the budget:
  status `awaiting_verification` with reason `verification_failed` and an
  `error` event carrying the round number and the verification error.
  The round is already closed; costs and interventions are kept and no
  later round starts (the last round included: never `finished`). A
  cancellation during a verification follows the path above, after the
  round verification is recorded `cancelled`.
- anything else: status `failed` with reason `internal_error`; only the
  exception type is logged (messages may carry request details).

Moderator decisions on an `awaiting_verification` debate run as tasks
like `start` (tracked, cancellable by `stop`, same outcomes):

- `retry_verification`: the debate is `running` while a new attempt
  verifies the persisted interventions of the awaiting round (nothing is
  regenerated), with the budget seeded from the ledger;
- `skip_verification`: the round becomes `skipped`.

On success the debate continues from the next round (graph state
`start_round`, `next_sequence` = highest stored sequence + 1) or, after
the last round, becomes `finished`; a failed retry leaves it
`awaiting_verification` again with the new error.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any, Literal, assert_never

import aiosqlite
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver

from agora.billing.budget import BudgetExceededError, BudgetGuard
from agora.billing.metered import CostUpdate
from agora.billing.models import CostBreakdown, format_eur
from agora.config import Settings
from agora.debate.errors import (
  DebateNotFoundError,
  InvalidStatusTransitionError,
)
from agora.debate.lifecycle import STOPPABLE_WITHOUT_TASK
from agora.debate.models import DebateStatus, RoundStatus
from agora.llm.errors import (
  LLMAuthenticationError,
  LLMError,
  LLMRateLimitError,
  LLMTimeoutError,
)
from agora.llm.factory import build_metered_llm
from agora.llm.ports import LLMClient
from agora.orchestration.events import EventSink
from agora.orchestration.fact_check import (
  RoundFactCheckStage,
  VerificationAwaitingDecision,
)
from agora.orchestration.graph import (
  DebateContext,
  LiveIntervention,
  announce_intervention,
  build_debate_graph,
  recursion_limit,
)
from agora.orchestration.grounding import RetrievalProvider
from agora.orchestration.state import initial_state
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.retrieval_log_repository import (
  SqliteRetrievalLogRepository,
)
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)

logger = logging.getLogger(__name__)

StopReason = Literal['moderator_stop', 'server_shutdown']
Action = Literal['start', 'retry_verification', 'skip_verification']
AWAITING_REASON = 'verification_failed'
Connect = Callable[[], Awaitable[aiosqlite.Connection]]

_STOP_MESSAGES: dict[StopReason, str] = {
  'moderator_stop': 'El moderador ha detenido el debate.',
  'server_shutdown': 'El servidor se ha detenido y el debate se interrumpió.',
}


class DebateAlreadyRunningError(RuntimeError):
  """The debate already has a running task."""


class DebateNotStartableError(ValueError):
  """Only debates in status `created` can be started."""

  def __init__(self, debate_id: str, status: DebateStatus) -> None:
    super().__init__(f'debate {debate_id} is {status.value}')
    self.status = status


class DebateNotAwaitingVerificationError(ValueError):
  """Only `awaiting_verification` debates accept a verification decision."""

  def __init__(self, debate_id: str, status: DebateStatus) -> None:
    super().__init__(f'debate {debate_id} is {status.value}')
    self.status = status


class _Run:
  def __init__(self) -> None:
    self.task: asyncio.Task[None] | None = None
    self.context: DebateContext | None = None
    self.stop_reason: StopReason = 'moderator_stop'
    # Set once the outcome is recorded: the task is only winding down.
    self.settled = False


class DebateRunner:
  """Starts, tracks and stops debate tasks."""

  def __init__(
    self,
    *,
    settings: Settings,
    inner_llm: LLMClient,
    sink: EventSink,
    checkpointer: BaseCheckpointSaver[Any],
    connect: Connect | None = None,
    retrieval_provider: RetrievalProvider | None = None,
  ) -> None:
    self._settings = settings
    self._inner = inner_llm
    self._sink = sink
    self._checkpointer = checkpointer
    self._connect = connect or (lambda: open_database(settings.database_path))
    self._retrieval = retrieval_provider
    self._runs: dict[str, _Run] = {}

  def is_running(self, debate_id: str) -> bool:
    return debate_id in self._runs

  def live(self, debate_id: str) -> LiveIntervention | None:
    """The intervention being streamed right now, if any."""
    run = self._runs.get(debate_id)
    if run is None or run.context is None:
      return None
    return run.context.live

  async def start(self, debate_id: str) -> None:
    """Start the debate in the background.

    Raises `DebateNotFoundError`, `DebateAlreadyRunningError` or
    `DebateNotStartableError`.
    """
    await self._launch(debate_id, 'start')

  async def retry_verification(self, debate_id: str) -> None:
    """Retry the failed round verification in the background, then go on.

    Raises `DebateNotFoundError`, `DebateAlreadyRunningError` or
    `DebateNotAwaitingVerificationError`.
    """
    await self._launch(debate_id, 'retry_verification')

  async def skip_verification(self, debate_id: str) -> None:
    """Continue without the failed round verification, in the background.

    Raises like `retry_verification`.
    """
    await self._launch(debate_id, 'skip_verification')

  async def _launch(self, debate_id: str, action: Action) -> None:
    current = self._runs.get(debate_id)
    if current is not None:
      ctx = current.context
      finished = ctx is not None and ctx.status is DebateStatus.FINISHED
      if not (current.settled or finished):
        raise DebateAlreadyRunningError(debate_id)
      # A run that already recorded its outcome is only winding down.
      await self.wait(debate_id)
      if debate_id in self._runs:
        raise DebateAlreadyRunningError(debate_id)
    run = _Run()
    self._runs[debate_id] = run
    conn: aiosqlite.Connection | None = None
    try:
      conn = await self._connect()
      context = await self._prepare(conn, debate_id, action)
      round_number = await _decision_round(context, action)
    except BaseException:
      del self._runs[debate_id]
      if conn is not None:
        await conn.close()
      raise
    run.context = context
    run.task = asyncio.create_task(
      self._run(run, context, conn, action, round_number),
      name=f'debate-{debate_id}',
    )
    # Let the task take its first step: a task cancelled before it ever
    # runs skips its body, so its cleanup (and connection close) would not
    # run either.
    await asyncio.sleep(0)

  async def wait_status_change(self, debate_id: str) -> None:
    """Wait until the current run persisted its first status change (or
    ended): a command is acknowledged only after its effect is stored."""
    run = self._runs.get(debate_id)
    if run is None or run.task is None or run.context is None:
      return
    changed = asyncio.ensure_future(run.context.status_persisted.wait())
    try:
      await asyncio.wait(
        {changed, run.task}, return_when=asyncio.FIRST_COMPLETED
      )
    finally:
      changed.cancel()

  async def stop(
    self, debate_id: str, *, reason: StopReason = 'moderator_stop'
  ) -> bool:
    """Cancel the debate and wait for it.

    A debate without a task that waits for the moderator (see
    `STOPPABLE_WITHOUT_TASK`) is stopped by persisting `stopped`. False
    when there was nothing to stop (unknown, `created`, terminal, or a
    run still being prepared).
    """
    run = self._runs.get(debate_id)
    if run is None:
      return await self._stop_without_task(debate_id, reason)
    if run.task is None:
      return False
    if not run.task.cancelling():
      run.stop_reason = reason
      run.task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
      await asyncio.shield(run.task)
    return True

  async def _stop_without_task(
    self, debate_id: str, reason: StopReason
  ) -> bool:
    conn = await self._connect()
    try:
      debates = SqliteDebateRepository(conn)
      debate = await debates.get(debate_id)
      if debate is None or debate.status not in STOPPABLE_WITHOUT_TASK:
        return False
      rounds = SqliteRoundRepository(conn)
      # A budget pause leaves its round open: stopping closes it.
      for round_ in await rounds.list_rounds(debate_id):
        if round_.status is not RoundStatus.RUNNING:
          continue
        await rounds.complete_round(
          debate_id, round_.number, status=RoundStatus.CANCELLED
        )
        await self._sink.publish(
          'round.completed',
          debate_id,
          {
            'round_number': round_.number,
            'status': RoundStatus.CANCELLED.value,
            'reason': reason,
          },
        )
      try:
        await debates.update_status(
          debate_id, DebateStatus.STOPPED, reason=reason
        )
      except InvalidStatusTransitionError:
        return False
    finally:
      await conn.close()
    await self._sink.publish(
      'debate.status',
      debate_id,
      {
        'status': DebateStatus.STOPPED.value,
        'reason': reason,
        'message': _STOP_MESSAGES[reason],
      },
    )
    return True

  async def wait(self, debate_id: str) -> None:
    """Wait until the debate task ends (for any reason)."""
    run = self._runs.get(debate_id)
    if run is not None and run.task is not None:
      with contextlib.suppress(asyncio.CancelledError):
        await asyncio.shield(run.task)

  async def shutdown(self) -> None:
    """Stop every running debate with reason `server_shutdown`."""
    await asyncio.gather(
      *(
        self.stop(debate_id, reason='server_shutdown')
        for debate_id in list(self._runs)
      )
    )

  async def _prepare(
    self, conn: aiosqlite.Connection, debate_id: str, action: Action
  ) -> DebateContext:
    debates = SqliteDebateRepository(conn)
    debate = await debates.get(debate_id)
    if debate is None:
      raise DebateNotFoundError(debate_id)
    if action == 'start':
      if debate.status is not DebateStatus.CREATED:
        raise DebateNotStartableError(debate_id, debate.status)
    elif debate.status is not DebateStatus.AWAITING_VERIFICATION:
      raise DebateNotAwaitingVerificationError(debate_id, debate.status)
    participants = await SqlitePersonaRepository(conn).list_participants_for(
      debate.party_ids
    )
    costs = SqliteCostRepository(conn)
    budget = BudgetGuard(
      debate.config.max_cost_eur,
      spent=await costs.total_for_debate(debate_id),
    )

    async def publish_cost(update: CostUpdate) -> None:
      breakdown = CostBreakdown.of(update.by_status)
      await self._sink.publish(
        'cost.updated',
        debate_id,
        {
          'total_eur': format_eur(update.total_eur),
          'by_agent': {k: format_eur(v) for k, v in update.by_agent.items()},
          'remaining_eur': format_eur(update.remaining_eur),
          'max_cost_eur': format_eur(budget.max_cost_eur),
          'actual_eur': format_eur(breakdown.actual_eur),
          'estimated_eur': format_eur(breakdown.estimated_eur),
          'has_incomplete': breakdown.has_incomplete,
        },
        intervention_id=update.record.intervention_id,
      )

    llm = build_metered_llm(
      self._settings,
      inner=self._inner,
      costs=costs,
      budget=budget,
      observer=publish_cost,
    )
    return DebateContext(
      debate=debate,
      participants=participants,
      debates=debates,
      rounds=SqliteRoundRepository(conn),
      llm=llm,
      sink=self._sink,
      default_model=self._settings.default_model,
      words_to_tokens=self._settings.words_to_tokens_factor,
      max_tokens_headroom=self._settings.max_tokens_headroom_factor,
      retrieval=self._retrieval,
      retrieval_logs=SqliteRetrievalLogRepository(conn),
      # The same metered client: verification calls count towards the
      # budget and are recorded in the ledger like interventions.
      fact_check=RoundFactCheckStage(
        llm=llm,
        verifications=SqliteVerificationRepository(conn),
        documents=SqliteDocumentRepository(conn),
        costs=costs,
        sink=self._sink,
        retrieval=self._retrieval,
        model=self._settings.resolved_fact_check_model,
        timeout_seconds=self._settings.fact_check_timeout_seconds,
      ),
      status=debate.status,
    )

  async def _run(
    self,
    run: _Run,
    ctx: DebateContext,
    conn: aiosqlite.Connection,
    action: Action,
    round_number: int,
  ) -> None:
    try:
      await self._body(ctx, action, round_number)
      run.settled = True
    except asyncio.CancelledError:
      # A cancel that lands after the finish node persisted FINISHED (e.g.
      # a shutdown while its status event is published) must not rewrite
      # a completed debate as stopped.
      if ctx.status is DebateStatus.FINISHED:
        raise
      run.settled = True
      await self._settle(
        ctx,
        conn,
        status=DebateStatus.STOPPED,
        reason=run.stop_reason,
        message=_STOP_MESSAGES[run.stop_reason],
      )
      raise
    except VerificationAwaitingDecision as signal:
      run.settled = True
      await self._settle(
        ctx,
        conn,
        status=DebateStatus.AWAITING_VERIFICATION,
        reason=AWAITING_REASON,
        message=_awaiting_message(signal),
        close_round=False,
        details={'round_number': signal.round_number, 'error': signal.error},
      )
    except BudgetExceededError as error:
      run.settled = True
      await self._settle(
        ctx,
        conn,
        status=DebateStatus.PAUSED,
        reason=error.reason,
        message=_budget_message(error),
        close_round=False,
      )
    except LLMError as error:
      run.settled = True
      await self._settle(
        ctx,
        conn,
        status=DebateStatus.FAILED,
        reason=_llm_reason(error),
        message='El proveedor del modelo de lenguaje ha fallado.',
      )
    except Exception as error:
      logger.error(
        'Debate %s failed with %s', ctx.debate_id, type(error).__name__
      )
      run.settled = True
      await self._settle(
        ctx,
        conn,
        status=DebateStatus.FAILED,
        reason='internal_error',
        message='Se produjo un error interno y el debate se detuvo.',
      )
    finally:
      self._runs.pop(ctx.debate_id, None)
      await conn.close()

  async def _body(
    self, ctx: DebateContext, action: Action, round_number: int
  ) -> None:
    """Apply the moderator decision on `round_number`, if any, then run
    the graph from the next round (or finish after the last one)."""
    config = ctx.debate.config
    stage = ctx.fact_check
    if action == 'start':
      start = 1
    elif stage is None:  # pragma: no cover - always built by `_prepare`
      raise RuntimeError('the fact-check stage is missing')
    else:
      if action == 'retry_verification':
        await ctx.set_status(DebateStatus.RUNNING)
        await stage.retry(
          debate=ctx.debate,
          participants=ctx.participants,
          round_number=round_number,
          interventions=await ctx.debates.list_interventions(ctx.debate_id),
        )
      elif action == 'skip_verification':
        await stage.skip(ctx.debate_id, round_number)
      else:  # pragma: no cover
        assert_never(action)
      start = round_number + 1
      if start > config.rounds:
        await ctx.set_status(DebateStatus.FINISHED)
        return
    stored = await ctx.debates.list_interventions(ctx.debate_id)
    next_sequence = max((i.sequence for i in stored), default=0) + 1
    graph = build_debate_graph(ctx).compile(checkpointer=self._checkpointer)
    graph_config: RunnableConfig = {
      'configurable': {'thread_id': ctx.debate_id},
      'recursion_limit': recursion_limit(
        config.rounds - start + 1, config.max_interventions_per_round
      ),
    }
    await graph.ainvoke(
      initial_state(
        ctx.debate_id, start_round=start, next_sequence=next_sequence
      ),
      graph_config,
    )

  async def _settle(
    self,
    ctx: DebateContext,
    conn: aiosqlite.Connection,
    *,
    status: DebateStatus,
    reason: str,
    message: str,
    close_round: bool = True,
    details: dict[str, Any] | None = None,
  ) -> None:
    """Record a non-normal outcome; never raises. `details` extends the
    `error` event payload."""
    try:
      # Discard a transaction an interrupted write may have left open.
      await conn.rollback()
      live, ctx.live = ctx.live, None
      if live is not None:
        await self._close_live(ctx, live, reason)
      if close_round and ctx.open_round is not None:
        await ctx.rounds.complete_round(
          ctx.debate_id, ctx.open_round, status=RoundStatus.CANCELLED
        )
        await self._sink.publish(
          'round.completed',
          ctx.debate_id,
          {
            'round_number': ctx.open_round,
            'status': RoundStatus.CANCELLED.value,
            'reason': reason,
          },
        )
        ctx.open_round = None
      await ctx.set_status(status, reason=reason, message=message)
      if status is not DebateStatus.STOPPED:
        await self._sink.publish(
          'error',
          ctx.debate_id,
          {'code': reason, 'message': message, **(details or {})},
        )
    except Exception as error:
      logger.error(
        'Could not record outcome of debate %s: %s',
        ctx.debate_id,
        type(error).__name__,
      )

  async def _close_live(
    self, ctx: DebateContext, live: LiveIntervention, reason: str
  ) -> None:
    # An interrupted write may still have landed; report what is stored.
    stored = await ctx.debates.list_interventions(
      ctx.debate_id, after_sequence=live.sequence - 1, limit=1
    )
    if stored and stored[0].id == live.intervention_id:
      await announce_intervention(ctx, stored[0])
      return
    await self._sink.publish(
      'intervention.cancelled',
      ctx.debate_id,
      {'reason': reason},
      intervention_id=live.intervention_id,
    )


async def _decision_round(ctx: DebateContext, action: Action) -> int:
  """The round awaiting the moderator's decision (0 for `start`)."""
  if action == 'start':
    return 0
  awaiting = None
  if ctx.fact_check is not None:
    awaiting = await ctx.fact_check.awaiting_round(ctx.debate_id)
  if awaiting is None:
    raise DebateNotAwaitingVerificationError(ctx.debate_id, ctx.status)
  return awaiting.round_number


def _awaiting_message(signal: VerificationAwaitingDecision) -> str:
  number = signal.round_number
  if signal.budget is not None:
    remaining = format_eur(max(signal.budget.remaining_eur, Decimal('0')))
    cause = (
      f'el presupuesto restante ({remaining} €) no cubre su coste estimado'
    )
  elif signal.error == 'timeout':
    cause = 'ha superado el tiempo máximo'
  else:
    cause = 'ha fallado'
  return (
    f'La verificación de la ronda {number} {cause}. El debate espera a '
    'que el moderador la reintente o continúe sin verificarla.'
  )


def _budget_message(error: BudgetExceededError) -> str:
  remaining = format_eur(max(error.remaining_eur, Decimal('0')))
  if error.reason == 'pricing_unavailable' or error.estimate_eur is None:
    return (
      'Debate en pausa: no se conoce el precio del modelo, así que no se '
      f'puede garantizar el límite de coste (quedan {remaining} €).'
    )
  estimate = format_eur(error.estimate_eur.quantize(Decimal('0.000001')))
  return (
    'Debate en pausa: el presupuesto restante '
    f'({remaining} €) no cubre el coste estimado de la siguiente '
    f'intervención ({estimate} €).'
  )


def _llm_reason(error: LLMError) -> str:
  if isinstance(error, LLMTimeoutError):
    return 'llm_timeout'
  if isinstance(error, LLMAuthenticationError):
    return 'llm_authentication'
  if isinstance(error, LLMRateLimitError):
    return 'llm_rate_limit'
  return 'llm_provider_error'
