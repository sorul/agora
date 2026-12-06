"""Runs debates as background asyncio tasks, independent of any client.

Each running debate owns one task and one SQLite connection of its own.
Repositories commit per statement and roll back on errors, so a connection
shared between concurrent debates could commit or roll back another
debate's half-done work; a private connection per run avoids that, and
SQLite (WAL mode) serializes writes across connections.

Web search: a run builds one `ExternalSearchService` (sharing its budget
guard, cost ledger and `cost.updated` observer) only when a search
provider is configured (`AGORA_SEARCH_PROVIDER`) and the debate has
`web_search_enabled`; it is handed to the speak node and to the
fact-check stage. Otherwise no search object exists.

Outcomes:

- a debate has no round or turn limit and never finishes by itself: it
  ends with `stop` (or pauses on its budget); `finished` only appears in
  debates stored by older versions.
- `stop` of a debate without a task that waits for the moderator
  (`paused`, `awaiting_verification`, `interrupted`, a leftover
  `pausing`): its still-open round is closed as `cancelled` and the
  status becomes `stopped` with reason `moderator_stop`; no task runs.
- cancelled (`stop` or `shutdown`): every live intervention (several
  during parallel openings) is announced as `intervention.cancelled`
  and its partial text is discarded, the open
  round is closed as `cancelled`, and the status becomes `stopped` with
  reason `moderator_stop` or `server_shutdown`.
- moderator `pause` of a running debate: `pausing` (reason
  `moderator_pause`) is persisted first, then the task is cancelled; the
  live intervention is announced as `intervention.cancelled` and its
  partial text is discarded (the metered client settles the cut call as
  `incomplete`), the open round stays `running` and the status becomes
  `paused` with reason `moderator_pause` (no `error` event). A round
  verification it cuts off becomes `paused` with error `moderator_pause`.
- `AutoPause` (config `pause_after_each_intervention`): raised by the
  graph when the next party speaker is about to be selected after a
  stored party turn (one pause after a whole parallel openings batch).
  Status `paused` with reason `auto_pause`, no `error` event; the open
  round stays `running` and `resume` continues as after a moderator
  pause. A resumed run starts with no turn pending, so it never pauses
  before its own first turn; a round or the debate ending pauses nothing.
- `BudgetExceededError`: status `paused` with reason `budget_exhausted` or
  `pricing_unavailable`, plus an `error` event explaining it in Spanish.
  The open round stays `running` until the moderator resumes or stops.
- `LLMError`: status `failed` with a safe reason such as `llm_timeout`.
- retrieval failures never end a debate: the turn
  just has no evidence (see `orchestration.grounding`).
- a round verification that fails (invalid output, LLM error, source
  policy, timeout, unexpected error) or is refused by the budget:
  status `awaiting_verification` with reason `verification_failed` and an
  `error` event carrying the round number and the verification error.
  The round is already closed; costs and interventions are kept and no
  later round starts. A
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
`start_round`, `next_sequence` = highest stored sequence + 1); a failed
retry leaves it
`awaiting_verification` again with the new error.

`resume` (from `paused` with any reason, or from `interrupted` unless the
reason notes a `checkpoint_mismatch`) also runs as a task, after a
budget re-check (see `_ensure_budget`). It continues from the persisted
transcript, never from the checkpoint (thread id = debate id is kept):

- the highest round is still open (`running` after a pause, `cancelled`
  after a crash): that round is reopened (`resume_round`) and the graph
  replays its persisted interventions, so counts, caps and the last
  speaker carry on; the cut-off intervention was never stored;
- the highest round is `completed`: its verification goes on first
  (`RoundFactCheckStage.resume`: a new attempt when a pause cut it off,
  `awaiting_verification` when it failed, nothing when settled), then
  the next round starts.

`moderate` adds a moderator message or a topic change (see
`agora.debate.moderation`) as a moderator row of the transcript. It is
accepted while the debate is `running`, `pausing`, `paused`,
`awaiting_verification` or `interrupted` (`not_running` for `created`
and terminal debates); a message's `addressed_to` must be a party of
the debate (`invalid_recipient`) and its `refers_to_intervention_id` a
party intervention of the debate (`invalid_reference`). Every check runs
before anything changes. The row takes the next sequence and the latest
round number (0 before any round), and is announced as
`intervention.completed`; then:

- no task (paused, awaiting, interrupted): persisted only; the status
  does not change and the next continuation reads it from the
  transcript;
- a message while a speaker is selected or streaming: that turn is cut
  like a pause, minus the status change (cancel reason
  `moderator_message`: `intervention.cancelled {reason:
  moderator_message}`, partial text never stored, the cut call settled
  `incomplete`, the round left open), the message is persisted and the
  run is relaunched at once through the resume path (action
  `continue`): the round is reopened and replayed, and the status stays
  `running` throughout (the relaunch only republishes `running`; no
  `pausing`/`paused`, no budget re-check: a refused first call pauses
  with `budget_exhausted` as usual);
- a message between turns (round end, verification), or a topic change
  at any point of a run: persisted without cancelling anything, under
  the context's transcript lock and after the sequence reserved for the
  turn in progress, so it applies from the next turn on.

`set_budget` replaces the debate's cost limit (`max_cost_eur`) in any
non-terminal status (`created`, `running`, `pausing`, `paused`,
`awaiting_verification`, `interrupted`; `not_running` otherwise). The
new limit may not be below what is already committed
(`budget_below_committed`): the ledger total of the debate, every
accounting status included (`pending` worst cases, `incomplete`
estimates), or, while a run is live, its guard's spent plus reserved
when that is higher (a reservation not yet in the ledger). Lowering the
limit is allowed down to that amount. A live run's `BudgetGuard` gets
the new limit synchronously (check and change with no await in between,
so no reservation can slip past it) and is put back should the write
fail; the next call is refused or allowed against the new limit at
once. The change is stored in `debates.config` plus a `budget_changes`
row (one transaction) and announced as `budget.updated`. It never
resumes or pauses anything: a `budget_exhausted` debate stays `paused`
until `resume` (whose budget re-check now passes), and an
`awaiting_verification` debate refused by the budget waits for
`retry_verification` (its new attempt runs with a guard seeded from
the new limit and the ledger).

`moderate` and `set_budget` take the accepted command record of a
moderator command with an id and write it in the same transaction as
the moderator row or the budget change (settling the `pending` record a
message that cut a turn left first; see `orchestration.commands`).

A message addressed to one party is a directed question (see
`agora.debate.questions`): it is stored as a `pending`
`directed_questions` row in the moderator row's transaction, which
re-checks that the debate is not terminal, so no question is ever left
pending in an ended debate (a debate has no round or turn limit, so a
question to a party of the debate can always still be answered). Every
terminal status write settles the
pending questions in its own commit (`stopped`/`failed` → `cancelled`,
`finished` → `unanswerable`) and returns them, announced as
`question.updated` after the status.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from decimal import Decimal
from typing import Any, Literal, Required, TypedDict, assert_never
from uuid import uuid4

import aiosqlite
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver

from agora.billing.budget import (
  BudgetBelowCommittedError,
  BudgetExceededError,
  BudgetGuard,
  cost_eur,
)
from agora.billing.metered import (
  CostObserver,
  CostUpdate,
  forget_cancellation,
  note_cancellation,
)
from agora.billing.models import CostBreakdown, TokenUsage, format_eur
from agora.config import Settings
from agora.debate.budget import BudgetChange, below_committed_message
from agora.debate.challenges import DROPPED_REASON, Challenge
from agora.debate.commands import CommandRecord
from agora.debate.errors import (
  DebateNotFoundError,
  InvalidStatusTransitionError,
  ModeratorInputRejectedError,
)
from agora.debate.lifecycle import STOPPABLE_WITHOUT_TASK, TERMINAL_STATUSES
from agora.debate.models import (
  MODERATOR_SPEAKER_ID,
  Debate,
  DebateStatus,
  Intervention,
  InterventionKind,
  RoundStatus,
)
from agora.debate.moderation import ModeratorInput
from agora.debate.questions import (
  DirectedQuestion,
)
from agora.knowledge.cache import RetrievalCache
from agora.llm.catalog import (
  ModelProfile,
  intervention_max_tokens,
  profile_for,
  resolve_role_model,
)
from agora.llm.errors import (
  LLMAuthenticationError,
  LLMError,
  LLMRateLimitError,
  LLMTimeoutError,
)
from agora.llm.factory import build_metered_llm, build_pricing
from agora.llm.ports import LLMClient
from agora.observability import (
  TraceKind,
  TraceRecorder,
  TraceStore,
  bind_log_context,
)
from agora.orchestration.challenges import (
  publish_challenges,
  trace_payload,
)
from agora.orchestration.directed_questions import (
  publish_question,
)
from agora.orchestration.events import EventSink
from agora.orchestration.fact_check import (
  RoundFactCheckStage,
  VerificationAwaitingDecision,
)
from agora.orchestration.graph import (
  RECURSION_LIMIT,
  AutoPause,
  DebateContext,
  LiveIntervention,
  announce_intervention,
  build_debate_graph,
  publish_intervention,
)
from agora.orchestration.grounding import RetrievalProvider
from agora.orchestration.hybrid_coordinator import HybridCoordination
from agora.orchestration.memory_keeper import MemoryKeeper, SummaryConfig
from agora.orchestration.repetition import (
  EmbeddingCache,
  RepetitionConfig,
  RepetitionDetection,
  local_embedder,
)
from agora.orchestration.state import initial_state
from agora.persistence.sqlite.budget_repository import SqliteBudgetRepository
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
)
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)
from agora.persistence.sqlite.external_source_repository import (
  SqliteExternalSourceRepository,
)
from agora.persistence.sqlite.memory_summary_repository import (
  SqliteMemorySummaryRepository,
)
from agora.persistence.sqlite.moderator_command_repository import (
  SqliteModeratorCommandRepository,
)
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.question_repository import (
  SqliteDirectedQuestionRepository,
)
from agora.persistence.sqlite.repetition_flag_repository import (
  SqliteRepetitionFlagRepository,
)
from agora.persistence.sqlite.retrieval_log_repository import (
  SqliteRetrievalLogRepository,
)
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.persistence.sqlite.transaction import SqliteUnitOfWork, transaction
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.search.models import SearchLimits
from agora.search.ports import SearchProvider
from agora.search.service import (
  ExternalSearchService,
  build_search_provider,
  search_capability_enabled,
)
from agora.shared.types import utc_now
from agora.verification.ports import ChunkLookup

logger = logging.getLogger(__name__)

StopReason = Literal['moderator_stop', 'server_shutdown']
CancelReason = (
  StopReason
  | Literal['moderator_pause', 'moderator_message', 'moderator_ended']
)
Action = Literal[
  'start',
  'retry_verification',
  'skip_verification',
  'resume',
  'continue',
  'close_round',
]
AWAITING_REASON = 'verification_failed'
PAUSE_REASON: Literal['moderator_pause'] = 'moderator_pause'
AUTO_PAUSE_REASON = 'auto_pause'
# Pauses the moderator asked for or the debate chose: no `error` event.
QUIET_REASONS = frozenset({PAUSE_REASON, AUTO_PAUSE_REASON, 'moderator_ended'})
AUTO_PAUSE_MESSAGE = (
  'Pausa automática tras la intervención. Pulsa Reanudar para continuar.'
)
ROUND_ENDED_MESSAGE = (
  'Ronda cerrada y verificada. Fija la siguiente pregunta o pulsa '
  'Reanudar para empezar la siguiente ronda.'
)
MESSAGE_REASON: Literal['moderator_message'] = 'moderator_message'
# A moderator `end_round`: the reason of the forced `EndRound`, of the
# round's completion and of the turn it cut.
END_ROUND_REASON: Literal['moderator_ended'] = 'moderator_ended'
# Statuses that accept moderator messages and topic changes.
MODERATABLE: frozenset[DebateStatus] = frozenset(
  {
    DebateStatus.RUNNING,
    DebateStatus.PAUSING,
    DebateStatus.PAUSED,
    DebateStatus.AWAITING_VERIFICATION,
    DebateStatus.INTERRUPTED,
  }
)
PAUSE_MESSAGE = 'El moderador ha pausado el debate.'
PAUSING_MESSAGE = 'Pausando el debate…'
Connect = Callable[[], Awaitable[aiosqlite.Connection]]

_STOP_MESSAGES: dict[StopReason, str] = {
  'moderator_stop': 'El moderador ha detenido el debate.',
  'server_shutdown': 'El servidor se ha detenido y el debate se interrumpió.',
}


class _RoundEnded(Exception):
  """A paused debate's closed round was verified: the debate pauses again
  before the next round (internal control flow of `close_round`)."""


class DebateAlreadyRunningError(RuntimeError):
  """The debate already has a running task."""


class DebateNotStartableError(ValueError):
  """Only debates in status `created` can be started."""

  def __init__(self, debate_id: str, status: DebateStatus) -> None:
    super().__init__(f'debate {debate_id} is {status.value}')
    self.status = status


class DebateNotResumableError(ValueError):
  """Only `paused` debates, and `interrupted` ones whose checkpoint
  matched the transcript, can be resumed."""

  def __init__(self, debate_id: str, status: DebateStatus) -> None:
    super().__init__(f'debate {debate_id} is {status.value}')
    self.status = status


class DebateBudgetExhaustedError(ValueError):
  """The remaining budget cannot cover the next intervention."""

  def __init__(self, debate_id: str, remaining_eur: Decimal) -> None:
    super().__init__(f'debate {debate_id} has {remaining_eur} EUR left')
    self.remaining_eur = remaining_eur


class DebateNotAwaitingVerificationError(ValueError):
  """Only `awaiting_verification` debates accept a verification decision."""

  def __init__(self, debate_id: str, status: DebateStatus) -> None:
    super().__init__(f'debate {debate_id} is {status.value}')
    self.status = status


class _Run:
  def __init__(self) -> None:
    self.task: asyncio.Task[None] | None = None
    self.context: DebateContext | None = None
    self.stop_reason: CancelReason = 'moderator_stop'
    # Set once the outcome is recorded: the task is only winding down.
    self.settled = False
    # A paused `end_round` is verifying the round it closed.
    self.closing = False


class TraceRecord(TypedDict, total=False):
  """One event for `DebateRunner.trace_later` (`TraceRecorder.record`
  arguments); `kind` is required. `current_round` stamps the debate's
  latest round number when the event is written."""

  kind: Required[TraceKind]
  current_round: bool
  round_number: int | None
  intervention_id: str | None
  agent_id: str | None
  payload: Mapping[str, Any] | None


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
    chunk_lookup: ChunkLookup | None = None,
    open_trace: Callable[[], Awaitable[TraceStore]] | None = None,
    search_provider: SearchProvider | None = None,
  ) -> None:
    self._settings = settings
    # The web search adapter (`AGORA_SEARCH_PROVIDER`); only used by
    # debates with `web_search_enabled` while the capability is on.
    self._search_provider = search_provider
    self._inner = inner_llm
    self._sink = sink
    self._checkpointer = checkpointer
    self._connect = connect or (lambda: open_database(settings.database_path))
    self._retrieval = retrieval_provider
    # Stored chunks by id: the fact-checker reads the passages speakers
    # cited in full (`KnowledgeRuntime.get_chunk`).
    self._chunks = chunk_lookup
    # Each run's diagnostic trace writes on a connection of its own,
    # opened on its first event (see `persistence.sqlite.trace_repository`).
    self._open_trace = open_trace or (
      lambda: SqliteTraceRepository.open(self._connect)
    )
    self._runs: dict[str, _Run] = {}
    # Debates being deleted: a launch waits for the deletion to end (then
    # finds the debate gone), and a deletion refuses a debate with a run.
    self._deleting: dict[str, asyncio.Event] = {}
    # Checkpoint threads a failed cleanup left behind, retried on the next
    # deletion (in memory only: a restart forgets them).
    self._orphan_threads: set[str] = set()
    # The last background trace write of each debate (`trace_later`).
    self._trace_tails: dict[str, asyncio.Task[None]] = {}

  @property
  def max_budget_eur(self) -> Decimal:
    """The highest limit `set_budget` accepts (`Settings`)."""
    return self._settings.max_budget_eur

  def committed_eur(self, debate_id: str) -> Decimal | None:
    """What the live run's guard has committed (spent plus reserved for
    calls in flight), or `None` without a live run."""
    run = self._runs.get(debate_id)
    ctx = None if run is None else run.context
    guard = None if ctx is None else ctx.budget
    return None if guard is None else guard.committed

  def is_running(self, debate_id: str) -> bool:
    return debate_id in self._runs

  def live(self, debate_id: str) -> LiveIntervention | None:
    """The intervention being streamed right now (the first by sequence
    during parallel openings), if any."""
    run = self._runs.get(debate_id)
    if run is None or run.context is None:
      return None
    return run.context.live

  def lives(self, debate_id: str) -> list[LiveIntervention]:
    """Every intervention being streamed right now, by sequence."""
    run = self._runs.get(debate_id)
    if run is None or run.context is None:
      return []
    return sorted(run.context.lives.values(), key=lambda live: live.sequence)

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

  async def resume(self, debate_id: str) -> None:
    """Continue a paused or interrupted debate in the background.

    Raises `DebateNotFoundError`, `DebateAlreadyRunningError`,
    `DebateNotResumableError` or `DebateBudgetExhaustedError`.
    """
    await self._launch(debate_id, 'resume')

  async def pause(self, debate_id: str) -> bool:
    """Pause a running debate and wait until `paused` is persisted.

    `pausing` is persisted first and the task is cancelled right after
    (no await in between, so the task cannot write another status
    first). True as well when the debate already is `pausing`/`paused`
    (idempotent); False when there is nothing to pause.
    """
    run = self._runs.get(debate_id)
    if (
      run is not None
      and run.task is not None
      and not run.settled
      and not run.task.cancelling()
      and await self._persist_pausing(debate_id)
    ):
      run.stop_reason = PAUSE_REASON
      if run.context is not None and run.context.fact_check is not None:
        run.context.fact_check.cancel_as_pause()
      # A task already done has run its `finally` (which forgets the
      # note): noting now would leak into the debate's next run.
      if run.task is not None and not run.task.done():
        note_cancellation(debate_id, run.stop_reason)
      run.task.cancel()
      await self.wait(debate_id)
      # The task records `paused`; should it have ended without doing so
      # (it was already winding down), the pause is completed here.
      await self._complete_pause(debate_id)
      return True
    if run is not None and run.settled:
      await self.wait(debate_id)
    debate = await self._read(debate_id)
    return debate is not None and debate.status in (
      DebateStatus.PAUSING,
      DebateStatus.PAUSED,
    )

  async def end_round(self, debate_id: str) -> bool:
    """Close the open round now (the moderator's `end_round`).

    Running: the task is cancelled like a moderator message does (the
    turn in progress is cut and discarded) and the run is relaunched
    with the round forced to end: it completes as an `EndRound` with
    reason `moderator_ended`, its verification runs and the next round
    starts. Paused (moderator, auto-pause or budget): the open round is
    completed at once and its verification runs right away (the debate is
    `running` while the reviewer works, then `paused` with reason
    `moderator_ended`, or `awaiting_verification` when it failed or the
    budget refused it); the next round is not started. The moderator may
    `change_topic`, then `resume` starts it directly (the persisted
    rounds are the only state, so it survives a restart). Idempotent when
    the round is already ending, being verified or closed. False when
    there is nothing to end (not running or paused).

    Raises `DebateNotFoundError`.
    """
    run = self._runs.get(debate_id)
    if run is not None and run.closing and not run.settled:
      return True  # the closed round is already being verified
    if run is not None and (
      run.settled or run.task is None or run.task.cancelling()
    ):
      # Winding down (pausing, stopping): act on its persisted outcome.
      await self.wait(debate_id)
      run = self._runs.get(debate_id)
    ctx = None if run is None else run.context
    if run is None or run.task is None or ctx is None:
      return await self._end_round_idle(debate_id)
    relaunch = False
    async with ctx.transcript_lock:
      if run.settled or run.task.done():
        pass
      elif ctx.round_ending:
        return True
      else:
        # No await between the check and the cancel.
        run.stop_reason = END_ROUND_REASON
        # A task already done has run its `finally` (which forgets the
        # note): noting now would leak into the debate's next run.
        if run.task is not None and not run.task.done():
          note_cancellation(debate_id, run.stop_reason)
        run.task.cancel()
        relaunch = True
    await self.wait(debate_id)
    return await self._end_round_idle(debate_id, relaunch=relaunch)

  async def _end_round_idle(
    self, debate_id: str, *, relaunch: bool = False
  ) -> bool:
    debate = await self._read(debate_id)
    if debate is None:
      raise DebateNotFoundError(debate_id)
    if debate.status is DebateStatus.RUNNING and relaunch:
      try:
        await self._launch(debate_id, 'continue', end_round=True)
      except (DebateAlreadyRunningError, DebateNotResumableError) as error:
        logger.warning(
          'Debate %s not relaunched after end_round: %s',
          debate_id,
          type(error).__name__,
        )
      return True
    if debate.status is not DebateStatus.PAUSED:
      return False
    closed = False
    conn = await self._connect()
    try:
      rounds = SqliteRoundRepository(conn)
      for round_ in await rounds.list_rounds(debate_id):
        if round_.status is not RoundStatus.RUNNING:
          continue
        closed = True
        await rounds.complete_round(debate_id, round_.number)
        await self._sink.publish(
          'round.completed',
          debate_id,
          {
            'round_number': round_.number,
            'status': RoundStatus.COMPLETED.value,
            'reason': END_ROUND_REASON,
          },
        )
    finally:
      await conn.close()
    if closed:
      # The independent reviewer acts now; the debate pauses again after.
      try:
        await self._launch(debate_id, 'close_round')
        await self.wait_status_change(debate_id)
      except (DebateAlreadyRunningError, DebateNotResumableError) as error:
        logger.warning(
          'Round of debate %s not verified after end_round: %s',
          debate_id,
          type(error).__name__,
        )
    return True

  async def moderate(
    self,
    debate_id: str,
    entry: ModeratorInput,
    *,
    command: CommandRecord | None = None,
  ) -> Intervention:
    """Persist a moderator message or topic change (see the module doc)
    and return the stored row.

    `command` (accepted, with an id) is recorded in the row's
    transaction: both are stored, or neither (its `settled_at` is set at
    that write).

    Raises `DebateNotFoundError` or `ModeratorInputRejectedError`.
    """
    await self._validate(debate_id, entry)
    run = self._runs.get(debate_id)
    if run is not None and (
      run.settled or run.task is None or run.task.cancelling()
    ):
      # Winding down (or being stopped): act on its persisted outcome.
      await self.wait(debate_id)
      run = self._runs.get(debate_id)
    ctx = None if run is None else run.context
    if run is None or run.task is None or ctx is None:
      return await self._moderate_idle(debate_id, entry, command=command)
    async with ctx.transcript_lock:
      if run.settled or run.task.done():
        relaunch = False
      elif (
        entry.kind is InterventionKind.MODERATOR
        and ctx.turn_sequence is not None
      ):
        # No await between the check and the cancel.
        run.stop_reason = MESSAGE_REASON
        # A task already done has run its `finally` (which forgets the
        # note): noting now would leak into the debate's next run.
        if run.task is not None and not run.task.done():
          note_cancellation(debate_id, run.stop_reason)
        run.task.cancel()
        relaunch = True
      else:
        return await self._store_moderation(
          debate_id,
          entry,
          after=ctx.turn_sequence,
          command=command,
        )
    await self.wait(debate_id)
    return await self._moderate_idle(
      debate_id, entry, relaunch=relaunch, command=command
    )

  async def set_budget(
    self,
    debate_id: str,
    max_cost_eur: Decimal,
    *,
    command_id: str | None = None,
    command: CommandRecord | None = None,
  ) -> BudgetChange:
    """Replace the debate's cost limit (see the module doc) and return
    the stored change. Never resumes or pauses anything. `command` is
    recorded in the change's transaction, like in `moderate`.

    Raises `DebateNotFoundError` or `ModeratorInputRejectedError`
    (`not_running` for a terminal debate, `budget_below_committed`).
    """
    conn = await self._connect()
    try:
      debate = await SqliteDebateRepository(conn).get(debate_id)
      if debate is None:
        raise DebateNotFoundError(debate_id)
      if debate.status in TERMINAL_STATUSES:
        raise ModeratorInputRejectedError('not_running')
      ledger = await SqliteCostRepository(conn).total_for_debate(debate_id)
      run = self._runs.get(debate_id)
      ctx = None if run is None else run.context
      guard = None if ctx is None else ctx.budget
      committed = ledger if guard is None else max(ledger, guard.committed)
      if max_cost_eur < committed:
        raise _below_committed(committed)
      previous = debate.config.max_cost_eur
      live_previous = None if guard is None else guard.max_cost_eur
      if guard is not None:
        # Synchronous check and change: no reservation lands in between.
        try:
          guard.set_limit(max_cost_eur)
        except BudgetBelowCommittedError as error:
          raise _below_committed(error.committed_eur) from error
      change = BudgetChange(
        debate_id=debate_id,
        previous_eur=previous,
        new_eur=max_cost_eur,
        committed_eur=committed,
        command_id=command_id,
        created_at=utc_now(),
      )
      applied = False
      try:
        async with transaction(conn):
          written = await SqliteBudgetRepository(conn).write(change)
          if written and command is not None:
            await SqliteModeratorCommandRepository(conn).save(_settled(command))
        applied = written
      finally:
        if not applied and guard is not None and live_previous is not None:
          # Not stored: the live limit goes back to the persisted one.
          guard.max_cost_eur = live_previous
      if not applied:
        # It ended (finished, stopped, failed) meanwhile.
        raise ModeratorInputRejectedError('not_running')
      if ctx is not None:
        config = ctx.debate.config.model_copy(
          update={'max_cost_eur': max_cost_eur}
        )
        ctx.debate = ctx.debate.model_copy(update={'config': config})
    finally:
      await conn.close()
    await self._sink.publish(
      'budget.updated',
      debate_id,
      {
        'max_cost_eur': format_eur(max_cost_eur),
        'previous_eur': format_eur(previous),
        'committed_eur': format_eur(committed),
        'remaining_eur': format_eur(max(max_cost_eur - committed, Decimal(0))),
        'command_id': command_id,
      },
    )
    return change

  async def _validate(self, debate_id: str, entry: ModeratorInput) -> None:
    conn = await self._connect()
    try:
      debates = SqliteDebateRepository(conn)
      debate = await debates.get(debate_id)
      if debate is None:
        raise DebateNotFoundError(debate_id)
      _check_moderatable(debate)
      if (
        entry.addressed_to is not None
        and entry.addressed_to not in debate.party_ids
      ):
        raise ModeratorInputRejectedError('invalid_recipient')
      interventions = await debates.list_interventions(debate_id)
      ref = entry.refers_to_intervention_id
      if ref is not None and not any(
        i.id == ref and i.is_party_turn for i in interventions
      ):
        raise ModeratorInputRejectedError('invalid_reference')
    finally:
      await conn.close()

  async def _moderate_idle(
    self,
    debate_id: str,
    entry: ModeratorInput,
    *,
    relaunch: bool = False,
    command: CommandRecord | None = None,
  ) -> Intervention:
    """Persist without a live task; relaunch the run a moderator message
    cut, unless it ended otherwise meanwhile (budget pause, finish)."""
    conn = await self._connect()
    try:
      debate = await SqliteDebateRepository(conn).get(debate_id)
      if debate is None:
        raise DebateNotFoundError(debate_id)
      _check_moderatable(debate)
    finally:
      await conn.close()
    stored = await self._store_moderation(debate_id, entry, command=command)
    if relaunch and debate.status is DebateStatus.RUNNING:
      try:
        await self._launch(debate_id, 'continue')
      except (DebateAlreadyRunningError, DebateNotResumableError) as error:
        # Someone else moved the debate on meanwhile: nothing to relaunch.
        logger.warning(
          'Debate %s not relaunched after a moderator message: %s',
          debate_id,
          type(error).__name__,
        )
    return stored

  async def _store_moderation(
    self,
    debate_id: str,
    entry: ModeratorInput,
    *,
    after: int | None = None,
    command: CommandRecord | None = None,
  ) -> Intervention:
    """Append the moderator row at the next free sequence (beyond
    `after`, the sequence reserved for a turn in progress), with the
    command record and, for a directed question, its `pending` question
    row in the same transaction, and announce them.

    A directed question re-checks inside that transaction that the debate
    is not terminal."""
    conn = await self._connect()
    try:
      debates = SqliteDebateRepository(conn)
      repo = SqliteDirectedQuestionRepository(conn)
      target = _directed_to(entry)
      question: DirectedQuestion | None = None
      dropped: list[Challenge] = []
      async with transaction(conn):
        # Under the write lock: neither a terminal status (which settles
        # the pending questions), nor a turn, round end or other question
        # can land between these reads and the inserts.
        stored = await debates.list_interventions(debate_id)
        rounds = await SqliteRoundRepository(conn).list_rounds(debate_id)
        if target is not None:
          current = await debates.get(debate_id)
          if current is None:
            raise DebateNotFoundError(debate_id)
          _check_moderatable(current)
        highest = max((i.sequence for i in stored), default=0)
        intervention = Intervention(
          id=uuid4().hex,
          debate_id=debate_id,
          round_number=max((r.number for r in rounds), default=0),
          sequence=max(highest, after or 0) + 1,
          speaker_id=MODERATOR_SPEAKER_ID,
          kind=entry.kind,
          content=entry.content,
          addressed_to=(
            () if entry.addressed_to is None else (entry.addressed_to,)
          ),
          message_kind=entry.message_kind,
          refers_to_intervention_id=entry.refers_to_intervention_id,
        )
        await debates.insert_intervention(intervention)
        if target is not None:
          question = await repo.insert(
            DirectedQuestion(
              debate_id=debate_id,
              moderator_intervention_id=intervention.id,
              target_party=target,
              created_at=intervention.created_at,
            )
          )
        if entry.kind is InterventionKind.TOPIC_CHANGE:
          # Kept simple: every pending challenge belongs to the old topic.
          dropped = await SqliteChallengeRepository(conn).drop_pending(
            debate_id,
            reason=DROPPED_REASON,
            round_number=intervention.round_number or None,
          )
        if command is not None:
          await SqliteModeratorCommandRepository(conn).save(_settled(command))
      await publish_intervention(self._sink, debates, intervention)
      if question is not None:
        await publish_question(self._sink, question)
      if entry.kind is InterventionKind.TOPIC_CHANGE:
        await self._announce_topic_change(intervention, dropped, command)
    finally:
      await conn.close()
    return intervention

  def trace_later(self, debate_id: str, events: Sequence[TraceRecord]) -> None:
    """Record diagnostic events outside a run in the background, after
    the events already scheduled for the debate (so a debate's events
    keep their order) and without delaying the caller: a trace write may
    wait for a run's write lock, and no ack or turn waits for it.
    Fail-safe (see `TraceRecorder`); `flush_traces` waits for them."""
    previous = self._trace_tails.get(debate_id)

    async def write() -> None:
      if previous is not None:
        await asyncio.wait([previous])
      recorder = TraceRecorder(self._open_trace)
      try:
        for event in events:
          fields = dict(event)
          if fields.pop('current_round', False):
            fields['round_number'] = await self._current_round(debate_id)
          await recorder.record(debate_id, **fields)  # type: ignore[arg-type]
      finally:
        await recorder.close()

    task = asyncio.create_task(write())
    self._trace_tails[debate_id] = task

    def done(finished: asyncio.Task[None]) -> None:
      if self._trace_tails.get(debate_id) is finished:
        del self._trace_tails[debate_id]
      if not finished.cancelled() and finished.exception() is not None:
        logger.warning(
          'Diagnostic trace events not stored',
          extra={'event': 'trace.write_failed'},
          exc_info=finished.exception(),
        )

    task.add_done_callback(done)

  async def _current_round(self, debate_id: str) -> int | None:
    """The debate's latest round number (`None` without rounds or when
    it cannot be read: a trace never fails for it)."""
    try:
      conn = await self._connect()
      try:
        rounds = await SqliteRoundRepository(conn).list_rounds(debate_id)
      finally:
        await conn.close()
    except Exception:
      return None
    return max((r.number for r in rounds), default=None)

  async def flush_traces(self) -> None:
    """Wait until every trace event scheduled by `trace_later` is
    written (or dropped)."""
    while self._trace_tails:
      await asyncio.wait(list(self._trace_tails.values()))

  async def _announce_topic_change(
    self,
    topic_change: Intervention,
    dropped: list[Challenge],
    command: CommandRecord | None,
  ) -> None:
    """Publish the challenges a persisted topic change dropped, and
    trace the change (`topic_changed`) and those challenges."""
    if dropped:
      await publish_challenges(self._sink, 'challenge.resolved', dropped)
    events: list[TraceRecord] = [
      {
        'kind': 'topic_changed',
        'round_number': topic_change.round_number or None,
        'intervention_id': topic_change.id,
        'agent_id': MODERATOR_SPEAKER_ID,
        'payload': {
          'topic': topic_change.content,
          'topic_chars': len(topic_change.content),
          'sequence': topic_change.sequence,
          'dropped_challenges': len(dropped),
          'command_id': None if command is None else command.command_id,
        },
      }
    ]
    events.extend(
      {
        'kind': 'challenge',
        'round_number': challenge.resolved_round,
        'intervention_id': topic_change.id,
        'agent_id': challenge.source_agent_id,
        'payload': trace_payload('dropped', challenge),
      }
      for challenge in dropped
    )
    self.trace_later(topic_change.debate_id, events)

  async def _read(self, debate_id: str) -> Debate | None:
    conn = await self._connect()
    try:
      return await SqliteDebateRepository(conn).get(debate_id)
    finally:
      await conn.close()

  async def _persist_pausing(self, debate_id: str) -> bool:
    conn = await self._connect()
    try:
      await SqliteDebateRepository(conn).update_status(
        debate_id, DebateStatus.PAUSING, reason=PAUSE_REASON
      )
    except (InvalidStatusTransitionError, DebateNotFoundError):
      return False
    finally:
      await conn.close()
    return True

  async def _complete_pause(self, debate_id: str) -> None:
    conn = await self._connect()
    try:
      debates = SqliteDebateRepository(conn)
      debate = await debates.get(debate_id)
      if debate is None or debate.status is not DebateStatus.PAUSING:
        return
      await debates.update_status(
        debate_id, DebateStatus.PAUSED, reason=PAUSE_REASON
      )
    finally:
      await conn.close()
    await self._sink.publish(
      'debate.status',
      debate_id,
      {
        'status': DebateStatus.PAUSED.value,
        'reason': PAUSE_REASON,
        'message': PAUSE_MESSAGE,
      },
    )

  async def _launch(
    self, debate_id: str, action: Action, *, end_round: bool = False
  ) -> None:
    while True:
      deleting = self._deleting.get(debate_id)
      if deleting is not None:
        # Mutually exclusive with `delete`: once it ends, the debate is
        # either gone (`DebateNotFoundError` below) or still launchable.
        await deleting.wait()
        continue
      current = self._runs.get(debate_id)
      if current is None:
        break
      if not current.settled:
        raise DebateAlreadyRunningError(debate_id)
      # A run that already recorded its outcome is only winding down.
      await self.wait(debate_id)
      if debate_id in self._runs:
        raise DebateAlreadyRunningError(debate_id)
    # No await from the checks above to the registration: a concurrent
    # `delete` sees either the deletion or the run, never neither.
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
    context.end_round_requested = end_round
    run.closing = action == 'close_round'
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
    if run.settled and not run.task.cancelling():
      # Already recording its outcome: cancelling now could cut that write
      # short. Let it finish, then stop what it left waiting (if anything).
      with contextlib.suppress(asyncio.CancelledError):
        await asyncio.shield(run.task)
      if await self._stop_without_task(debate_id, reason):
        return True
      debate = await self._read(debate_id)
      return debate is not None and debate.status is DebateStatus.STOPPED
    if not run.task.cancelling():
      run.stop_reason = reason
      # A task already done has run its `finally` (which forgets the
      # note): noting now would leak into the debate's next run.
      if run.task is not None and not run.task.done():
        note_cancellation(debate_id, run.stop_reason)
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
        settled = await debates.update_status(
          debate_id, DebateStatus.STOPPED, reason=reason
        )
      except InvalidStatusTransitionError:
        return False
      await self._sink.publish(
        'debate.status',
        debate_id,
        {
          'status': DebateStatus.STOPPED.value,
          'reason': reason,
          'message': _STOP_MESSAGES[reason],
        },
      )
      # Settled with the status write: announce them after it.
      for question in settled:
        await publish_question(self._sink, question)
    finally:
      await conn.close()
    return True

  async def delete(
    self, debate_id: str, remove: Callable[[], Awaitable[bool]]
  ) -> bool:
    """Delete a debate without a run: `remove` deletes its rows (False
    when it refused), then its checkpoint is dropped (`forget`).

    False, without calling `remove`, while the debate has a run (being
    prepared included) or another deletion. A launch arriving meanwhile
    waits for the deletion, then raises `DebateNotFoundError`.
    """
    if debate_id in self._runs or debate_id in self._deleting:
      return False
    done = asyncio.Event()
    self._deleting[debate_id] = done
    try:
      removed = await remove()
    finally:
      del self._deleting[debate_id]
      done.set()
    if removed:
      await self.forget(debate_id)
    return removed

  async def forget(self, debate_id: str) -> None:
    """Drop the LangGraph checkpoint of a deleted debate (thread id =
    debate id), and those earlier failed cleanups left behind. Only for
    debates without a run.

    Best effort: the rows are already gone, so a failure is logged and
    the thread retried on the next deletion (a restart forgets it: the
    checkpoint then stays, unreachable, in the checkpoint database).
    """
    for thread_id in [debate_id, *sorted(self._orphan_threads)]:
      try:
        await self._checkpointer.adelete_thread(thread_id)
      except asyncio.CancelledError:
        # Cancelled (a client disconnect): retried like a failure.
        self._orphan_threads.add(thread_id)
        raise
      except Exception as error:
        self._orphan_threads.add(thread_id)
        logger.warning(
          'Debate %s: could not delete its checkpoint (%s: %s)',
          thread_id,
          type(error).__name__,
          error,
        )
      else:
        self._orphan_threads.discard(thread_id)

  async def wait(self, debate_id: str) -> None:
    """Wait until the debate task ends (for any reason)."""
    run = self._runs.get(debate_id)
    if run is not None and run.task is not None:
      with contextlib.suppress(asyncio.CancelledError):
        await asyncio.shield(run.task)

  async def shutdown(self) -> None:
    """Stop every running debate with reason `server_shutdown`, then
    wait for the background trace writes."""
    await asyncio.gather(
      *(
        self.stop(debate_id, reason='server_shutdown')
        for debate_id in list(self._runs)
      )
    )
    await self.flush_traces()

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
    elif action == 'resume':
      if not _resumable(debate):
        raise DebateNotResumableError(debate_id, debate.status)
    elif action == 'continue':
      # Internal: relaunch a run a moderator message cut off.
      if debate.status is not DebateStatus.RUNNING:
        raise DebateNotResumableError(debate_id, debate.status)
    elif action == 'close_round':
      # Internal: verify the round a paused `end_round` just closed.
      if debate.status is not DebateStatus.PAUSED:
        raise DebateNotResumableError(debate_id, debate.status)
    elif debate.status is not DebateStatus.AWAITING_VERIFICATION:
      raise DebateNotAwaitingVerificationError(debate_id, debate.status)
    participants = await SqlitePersonaRepository(conn).list_participants_for(
      debate.party_ids
    )
    # Ledger writes and a parallel openings batch's persistence share it
    # (see `DebateContext.write_lock`).
    write_lock = asyncio.Lock()
    costs = SqliteCostRepository(conn, lock=write_lock)
    budget = BudgetGuard(
      debate.config.max_cost_eur,
      spent=await costs.total_for_debate(debate_id),
    )
    if action == 'resume':
      self._ensure_budget(debate, budget)

    async def publish_cost(update: CostUpdate) -> None:
      breakdown = CostBreakdown.of(update.by_status)
      await self._sink.publish(
        'cost.updated',
        debate_id,
        {
          'total_eur': format_eur(update.total_eur),
          'by_agent': {k: format_eur(v) for k, v in update.by_agent.items()},
          'remaining_eur': format_eur(update.remaining_eur),
          'committed_eur': format_eur(max(update.total_eur, budget.committed)),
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
    documents = SqliteDocumentRepository(conn)
    profile = self._debate_profile(debate)
    checker = resolve_role_model('fact_check', profile.id, self._settings)
    extractor = resolve_role_model(
      'claim_extraction', profile.id, self._settings
    )
    trace = TraceRecorder(self._open_trace)
    # Per run: repeated queries reuse one embedding and search; the
    # corpus version invalidates it.
    retrieval_cache = RetrievalCache()
    coordinator_model = resolve_role_model(
      'coordinator', profile.id, self._settings
    )
    summary_model = resolve_role_model('summary', profile.id, self._settings)
    verifications = SqliteVerificationRepository(conn)
    challenges = SqliteChallengeRepository(conn)
    transactions = SqliteUnitOfWork(conn)
    search = self._web_search(
      conn,
      debate,
      budget=budget,
      costs=costs,
      lock=write_lock,
      observer=publish_cost,
    )
    memory = MemoryKeeper(
      debate_id=debate.id,
      initial_topic=debate.topic,
      acronyms={p.party.id: p.party.acronym for p in participants},
      repo=SqliteMemorySummaryRepository(conn),
      transactions=transactions,
      # The same metered client: summaries count towards the budget.
      llm=llm,
      config=SummaryConfig(
        model=summary_model.id,
        batch=self._settings.memory_summary_batch,
        max_chars=self._settings.memory_summary_max_chars,
        timeout_seconds=self._settings.memory_summary_timeout_seconds,
      ),
      verifications=verifications,
      challenges=challenges,
    )
    return DebateContext(
      debate=debate,
      participants=participants,
      debates=debates,
      rounds=SqliteRoundRepository(conn),
      transactions=transactions,
      llm=llm,
      sink=self._sink,
      default_model=profile.id,
      words_to_tokens=self._settings.words_to_tokens_factor,
      max_tokens_headroom=self._settings.max_tokens_headroom_factor,
      model_profile=profile,
      retrieval=self._retrieval,
      retrieval_logs=SqliteRetrievalLogRepository(conn),
      retrieval_cache=retrieval_cache,
      documents=documents,
      # The same metered client: verification calls count towards the
      # budget and are recorded in the ledger like interventions.
      questions=SqliteDirectedQuestionRepository(conn),
      challenges=challenges,
      memory=memory,
      challenge_expiry_rounds=self._settings.challenge_expiry_rounds,
      max_pair_exchanges=self._settings.max_pair_exchanges,
      hybrid=HybridCoordination(
        model=coordinator_model.id,
        timeout_seconds=self._settings.coordinator_timeout_seconds,
        max_calls_per_round=self._settings.coordinator_max_calls_per_round,
        enabled=self._settings.hybrid_coordination_enabled,
      ),
      fact_check=RoundFactCheckStage(
        llm=llm,
        verifications=verifications,
        documents=documents,
        costs=costs,
        sink=self._sink,
        retrieval=self._retrieval,
        chunks=self._chunks,
        model=checker.id,
        timeout_seconds=self._settings.fact_check_timeout_seconds,
        extraction_max_tokens=extractor.fact_check_extraction_tokens,
        verification_max_tokens=checker.fact_check_verification_tokens,
        reasoning_effort=checker.reasoning_effort,
        extraction_model=extractor.id,
        extraction_cache=verifications,
        retrieval_cache=retrieval_cache,
        trace=trace,
        search=search,
        max_searches_per_intervention=(
          self._settings.search_max_per_intervention
        ),
      ),
      status=debate.status,
      budget=budget,
      trace=trace,
      max_parallel_llm_calls=self._settings.max_parallel_llm_calls,
      write_lock=write_lock,
      repetition=self._repetition(conn),
      search=search,
    )

  def _web_search(
    self,
    conn: aiosqlite.Connection,
    debate: Debate,
    *,
    budget: BudgetGuard,
    costs: SqliteCostRepository,
    lock: asyncio.Lock,
    observer: CostObserver,
  ) -> ExternalSearchService | None:
    """The run's web search: only when a provider is configured and the
    debate opted in; otherwise `None` (no search object, no adapter
    call). It shares the debate's budget guard and cost ledger."""
    settings = self._settings
    if not (
      search_capability_enabled(settings) and debate.config.web_search_enabled
    ):
      return None
    if self._search_provider is None:
      self._search_provider = build_search_provider(settings)
    return ExternalSearchService(
      debate.id,
      web_search_enabled=True,
      provider=self._search_provider,
      limits=SearchLimits.of(settings),
      budget=budget,
      costs=costs,
      sources=SqliteExternalSourceRepository(conn, lock=lock),
      fx_usd_to_eur=settings.usd_to_eur_rate,
      observer=observer,
    )

  def _repetition(
    self, conn: aiosqlite.Connection
  ) -> RepetitionDetection | None:
    """The run's repetition detection, or `None` when disabled. It embeds
    with the knowledge runtime (already in use for retrieval); without
    one it keeps to the lexical signals, so a check never loads an
    embedding model by itself."""
    settings = self._settings
    if not settings.repetition_detection_enabled:
      return None
    embed = None
    if self._retrieval is not None:
      embed = local_embedder(self._retrieval)
    return RepetitionDetection(
      flags=SqliteRepetitionFlagRepository(conn),
      config=RepetitionConfig(
        similarity_threshold=settings.repetition_similarity_threshold,
        ngram_threshold=settings.repetition_ngram_threshold,
      ),
      cache=EmbeddingCache(embed),
    )

  def _debate_profile(self, debate: Debate) -> ModelProfile:
    """The debate's model profile; configs stored before Phase 4.2 have
    no model and use `AGORA_DEFAULT_MODEL`."""
    return profile_for(debate.config.model or self._settings.default_model)

  def _ensure_budget(self, debate: Debate, budget: BudgetGuard) -> None:
    """Refuse a resume the guard would refuse at its first call.

    The exact estimate depends on the next prompt, so this uses its lower
    bound: the output tokens of one intervention (reasoning headroom
    included) at the price of the debate's model, which every speaker
    uses. A resume that passes may still pause again with
    `budget_exhausted` at that first call.
    """
    remaining = budget.remaining
    profile = self._debate_profile(debate)
    max_tokens = intervention_max_tokens(
      profile,
      debate.config.max_words_per_intervention,
      self._settings.words_to_tokens_factor
      * self._settings.max_tokens_headroom_factor,
    )
    price = build_pricing(self._settings).price_for(profile.id)
    floor = (
      None
      if price is None
      else cost_eur(
        price,
        TokenUsage(prompt_tokens=0, completion_tokens=max_tokens),
        fx_usd_to_eur=self._settings.usd_to_eur_rate,
      )
    )
    if remaining <= 0 or (floor is not None and floor > remaining):
      raise DebateBudgetExhaustedError(debate.id, remaining)

  async def _run(
    self,
    run: _Run,
    ctx: DebateContext,
    conn: aiosqlite.Connection,
    action: Action,
    round_number: int,
  ) -> None:
    with bind_log_context(debate_id=ctx.debate_id):
      await self._run_bound(run, ctx, conn, action, round_number)

  async def _run_bound(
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
      run.settled = True
      if run.stop_reason in (MESSAGE_REASON, END_ROUND_REASON):
        await self._yield_turn(ctx, conn, run.stop_reason)
        raise
      if run.stop_reason == PAUSE_REASON:
        await self._settle(
          ctx,
          conn,
          status=DebateStatus.PAUSED,
          reason=PAUSE_REASON,
          message=PAUSE_MESSAGE,
          close_round=False,
          announce=DebateStatus.PAUSING,
        )
        raise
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
    except _RoundEnded:
      run.settled = True
      await self._settle(
        ctx,
        conn,
        status=DebateStatus.PAUSED,
        reason=END_ROUND_REASON,
        message=ROUND_ENDED_MESSAGE,
        close_round=False,
      )
    except AutoPause:
      run.settled = True
      await self._settle(
        ctx,
        conn,
        status=DebateStatus.PAUSED,
        reason=AUTO_PAUSE_REASON,
        message=AUTO_PAUSE_MESSAGE,
        close_round=False,
      )
    except BudgetExceededError as error:
      run.settled = True
      logger.warning(
        'Debate paused by its budget',
        extra={'event': 'debate.budget_paused', 'reason': error.reason},
      )
      await ctx.record_trace('budget_paused', payload={'reason': error.reason})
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
      reason = _llm_reason(error)
      logger.warning(
        'Debate failed: LLM error',
        extra={
          'event': 'debate.failed',
          'reason': reason,
          'error_type': type(error).__name__,
        },
      )
      await ctx.record_trace(
        'execution_failed',
        payload={'reason': reason, 'error_type': type(error).__name__},
      )
      await self._settle(
        ctx,
        conn,
        status=DebateStatus.FAILED,
        reason=reason,
        message='El proveedor del modelo de lenguaje ha fallado.',
      )
    except Exception as error:
      logger.error(
        'Debate %s failed with %s',
        ctx.debate_id,
        type(error).__name__,
        extra={
          'event': 'debate.failed',
          'reason': 'internal_error',
          'error_type': type(error).__name__,
        },
      )
      await ctx.record_trace(
        'execution_failed',
        payload={
          'reason': 'internal_error',
          'error_type': type(error).__name__,
        },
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
      forget_cancellation(ctx.debate_id)
      if ctx.trace is not None:
        await ctx.trace.close()
      await conn.close()

  async def _body(
    self, ctx: DebateContext, action: Action, round_number: int
  ) -> None:
    """Apply the moderator decision on `round_number`, if any, then run
    the graph from the next round."""
    stage = ctx.fact_check
    reopen = False
    if action == 'start':
      start = 1
    elif action == 'close_round':
      # `_resume_point` verifies the last (closed) round; the debate then
      # pauses instead of starting the next one.
      await self._resume_point(ctx)
      raise _RoundEnded
    elif action == 'resume' or action == 'continue':
      start, reopen = await self._resume_point(ctx)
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
    stored = await ctx.debates.list_interventions(ctx.debate_id)
    next_sequence = max((i.sequence for i in stored), default=0) + 1
    graph = build_debate_graph(ctx).compile(checkpointer=self._checkpointer)
    graph_config: RunnableConfig = {
      'configurable': {'thread_id': ctx.debate_id},
      'recursion_limit': RECURSION_LIMIT,
    }
    await graph.ainvoke(
      initial_state(
        ctx.debate_id,
        start_round=start,
        next_sequence=next_sequence,
        resume_round=reopen,
      ),
      graph_config,
    )

  async def _resume_point(self, ctx: DebateContext) -> tuple[int, bool]:
    """Where a resumed debate continues: `(round, reopen)` (see the
    module doc)."""
    rounds = await ctx.rounds.list_rounds(ctx.debate_id)
    if not rounds:
      return 1, False
    last = rounds[-1]
    if last.status is not RoundStatus.COMPLETED:
      return last.number, True
    await ctx.set_status(DebateStatus.RUNNING)
    if ctx.fact_check is not None:
      await ctx.fact_check.resume(
        debate=ctx.debate,
        participants=ctx.participants,
        round_number=last.number,
        interventions=await ctx.debates.list_interventions(ctx.debate_id),
      )
    return last.number + 1, False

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
    announce: DebateStatus | None = None,
  ) -> None:
    """Record a non-normal outcome; never raises. `details` extends the
    `error` event payload. `announce` is a status already persisted by
    someone else (`pausing`), published first so events keep order."""
    try:
      # Discard a transaction an interrupted write may have left open.
      await conn.rollback()
      if announce is not None:
        await self._sink.publish(
          'debate.status',
          ctx.debate_id,
          {
            'status': announce.value,
            'reason': reason,
            'message': PAUSING_MESSAGE,
          },
        )
      for live in ctx.take_lives():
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
      if status is not DebateStatus.STOPPED and reason not in QUIET_REASONS:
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

  async def _yield_turn(
    self,
    ctx: DebateContext,
    conn: aiosqlite.Connection,
    reason: str = MESSAGE_REASON,
  ) -> None:
    """Close the turn a moderator message (or `end_round`) cut; the
    status (`running`) and the open round stay as they are. Never
    raises."""
    try:
      await conn.rollback()
      for live in ctx.take_lives():
        await self._close_live(ctx, live, reason)
    except Exception as error:
      logger.error(
        'Could not close the cut turn of debate %s: %s',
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
  """The round awaiting the moderator's decision (0 for `start`,
  `resume` and `continue`)."""
  if action in ('start', 'resume', 'continue', 'close_round'):
    return 0
  awaiting = None
  if ctx.fact_check is not None:
    awaiting = await ctx.fact_check.awaiting_round(ctx.debate_id)
  if awaiting is None:
    raise DebateNotAwaitingVerificationError(ctx.debate_id, ctx.status)
  return awaiting.round_number


def _below_committed(committed: Decimal) -> ModeratorInputRejectedError:
  return ModeratorInputRejectedError(
    'budget_below_committed', below_committed_message(committed)
  )


def _settled(command: CommandRecord) -> CommandRecord:
  """The command record as written next to its effect."""
  return command.model_copy(update={'settled_at': utc_now()})


def _directed_to(entry: ModeratorInput) -> str | None:
  """The target of a directed question (a moderator message to one
  party), else `None`."""
  if entry.kind is not InterventionKind.MODERATOR:
    return None
  return entry.addressed_to


def _check_moderatable(debate: Debate) -> None:
  if debate.status not in MODERATABLE:
    raise ModeratorInputRejectedError('not_running')


def _resumable(debate: Debate) -> bool:
  if debate.status is DebateStatus.PAUSED:
    return True
  return debate.status is DebateStatus.INTERRUPTED and (
    'checkpoint_mismatch' not in (debate.status_reason or '')
  )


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
