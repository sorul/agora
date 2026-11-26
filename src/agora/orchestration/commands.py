"""Moderator commands: one serialized entry point in front of the runner.

`ModeratorCommandService.handle` applies one `ModeratorCommand` and
returns its settled `CommandRecord`. It adds no second orchestration:
the `DebateRunner` still owns the tasks and the status outcomes; the
service only orders, validates, deduplicates and records commands.

- Ordering: one asyncio lock per debate serializes every command of that
  debate, from any connection, in arrival order (no concurrent start or
  resume of the same debate).
- Dedupe: a command with a `command_id` already settled for the debate
  returns the stored record unchanged and is not applied again; this is
  checked under the lock, so concurrent duplicates also apply once (a
  duplicate of a command still running waits for the lock, then
  replays it).
- Validation: against the persisted debate (`debate_not_found`;
  `stale_command` when `expected_status` differs from the persisted
  status), then the runner's own guards (`not_startable`,
  `already_running`, `not_awaiting_verification`, `not_running`,
  `not_resumable`, `budget_exhausted`). `moderator_message` and
  `change_topic` validate their payload first (`invalid_payload`, with
  a specific Spanish message), then the runner checks the debate
  (`not_running`, `invalid_recipient`, `invalid_reference`; see
  `DebateRunner.moderate`). `set_budget` likewise (`invalid_payload`,
  see `agora.debate.budget`; then `not_running` for a terminal debate
  and `budget_below_committed` with the committed amount, see
  `DebateRunner.set_budget`). `end_round` is rejected `not_running`
  unless the debate is running or paused; while running it cuts the turn
  in progress and forces the round to end, while paused it completes the
  open round at once and the debate stays paused (see
  `DebateRunner.end_round`).
- Acceptance is returned only after the effect is persisted: `stop` waits
  for the task to record `stopped` (or persists it itself for a debate
  without a task); `pause` waits for `paused` (a debate already `pausing`
  or `paused` is accepted without any change); `start`, `resume` and the
  verification decisions wait for the run's first persisted status
  change; a moderator message or topic change is acknowledged once its
  row is persisted and announced (and, for a message that cut a turn,
  once the run is relaunched); a budget change once the new limit is
  stored (and applied to a live run).
- Concurrent `resume` commands: the lock applies them one after the
  other, so the first relaunches the task and is acknowledged once
  `running` is persisted; the next finds the task (runner `_runs`
  guard) and is rejected with `already_running`. A repeated
  `command_id` replays the first outcome instead.
- Recording: only commands with an id are stored (`moderator_commands`);
  a debate that does not exist has nothing to attach a record to. The
  ack is sent only after the record is committed:

  - a rejection found before any effect (`stale_command`, a runner
    guard of a pure-SQLite command) is stored directly as `rejected`;
  - pure-SQLite effects (moderator message or topic change stored
    without cutting a turn, `set_budget`) write the `accepted` record in
    the effect's own transaction (`DebateRunner.moderate`/`set_budget`):
    both commit or neither does, so a failed record write leaves the
    effect unapplied and the command unacknowledged;
  - task effects (`start`, `stop`, `pause`, `resume`, the verification
    decisions, and a `moderator_message` sent while a run is live, which
    may cut its turn) are recorded `pending` (committed, with the
    debate status they were validated against) before the effect and
    settled `accepted`/`rejected` once it is persisted. A message's
    pending record is settled in the transaction of its moderator row.
    No write transaction stays open while the effect awaits a task.

  A crash before a pending command settles leaves it pending; startup
  recovery settles it from the persisted debate state
  (`orchestration.recovery.settle_pending_commands`) before any command
  is served, so a duplicate after the restart replays that outcome.
- Cancellation: each command runs in a task held by the service, so
  cancelling the caller (a client that disconnects while its command
  waits for the effect) only stops waiting for the ack; the command
  still settles, and a resent id replays that outcome. An effect that
  raises (or a task cancelled at shutdown, see `shutdown`) settles its
  pending record with the recovery rule
  (`orchestration.recovery.settled_command`) before the error goes on.
  A pending record seen under the lock has no task left in this process
  (that settle write failed too): it is settled there with the same
  rule and stored, never applied again, so an id never gets two
  different answers.
- A debate deleted before its command settles is answered
  `debate_not_found` (its records went with it), never `accepted`.
- Tracing: every settled outcome (accepted or rejected, with or without
  an id) records one `moderator_command` trace event once its record is
  committed: the command id and type, the outcome and rejection code,
  the round and, for a moderator message or topic change, its
  intervention id (never the message text). A replayed command id
  records nothing (its event was recorded when it settled), nor does a
  `debate_not_found` rejection (no debate to attach it to). The trace is
  fail-safe and written in the background, in order per debate
  (`DebateRunner.trace_later`): a lost or slow event never fails or
  delays the command's outcome or its ack.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import aiosqlite

from agora.debate.budget import parse_budget
from agora.debate.commands import (
  COMMAND_INTERRUPTED,
  COMMAND_INTERRUPTED_MESSAGE,
  CommandRecord,
  CommandType,
  ModeratorCommand,
  PendingCommand,
)
from agora.debate.errors import (
  DebateNotFoundError,
  DuplicateCommandError,
  ModeratorInputRejectedError,
)
from agora.debate.models import MODERATOR_SPEAKER_ID, Intervention
from agora.debate.moderation import parse_moderator_message, parse_topic_change
from agora.orchestration.recovery import settled_command
from agora.orchestration.runner import (
  DebateAlreadyRunningError,
  DebateBudgetExhaustedError,
  DebateNotAwaitingVerificationError,
  DebateNotResumableError,
  DebateNotStartableError,
  DebateRunner,
)
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.moderator_command_repository import (
  SqliteModeratorCommandRepository,
)
from agora.shared.types import utc_now

logger = logging.getLogger(__name__)

Connect = Callable[[], Awaitable[aiosqlite.Connection]]

# How long shutdown waits for the commands in flight before cancelling.
SHUTDOWN_TIMEOUT_S = 5.0

# Commands whose effect runs (or cancels) a task: recorded pending first.
TASK_COMMANDS: frozenset[CommandType] = frozenset(
  {
    'start',
    'stop',
    'pause',
    'resume',
    'end_round',
    'retry_verification',
    'skip_verification',
  }
)

REJECTION_MESSAGES: dict[str, str] = {
  'debate_not_found': 'El debate no existe.',
  'invalid_message': (
    'Mensaje no válido: se espera JSON con "type" igual a "start", "stop",'
    ' "pause", "resume", "retry_verification", "skip_verification",'
    ' "moderator_message", "change_topic", "set_budget" o "end_round".'
  ),
  'invalid_payload': 'Los datos de la orden no son válidos.',
  'invalid_recipient': (
    'El destinatario no es un partido participante en este debate.'
  ),
  'invalid_reference': (
    'La intervención referida no pertenece a este debate o no es de un partido.'
  ),
  'already_running': 'El debate ya está en marcha.',
  'not_startable': 'Solo se puede iniciar un debate recién creado.',
  'not_running': 'El debate no está en marcha.',
  'not_resumable': (
    'Solo se puede reanudar un debate en pausa o interrumpido de forma'
    ' recuperable.'
  ),
  'budget_exhausted': (
    'No se puede reanudar: el presupuesto restante no cubre la siguiente'
    ' intervención.'
  ),
  'not_awaiting_verification': (
    'El debate no está esperando una decisión sobre la verificación.'
  ),
  'budget_below_committed': (
    'El nuevo presupuesto no puede ser inferior al coste ya comprometido.'
  ),
  'stale_command': (
    'La orden no se aplicó: el estado del debate ha cambiado desde que se'
    ' envió.'
  ),
  COMMAND_INTERRUPTED: COMMAND_INTERRUPTED_MESSAGE,
}


# Payload keys of a command copied into its trace event: identifiers and
# options only, never the moderator's text or a topic.
TRACED_PAYLOAD_KEYS = (
  'message_kind',
  'addressed_to',
  'refers_to_intervention_id',
  'max_cost_eur',
)


@dataclass(frozen=True)
class _Outcome:
  """A settled command and what its trace event needs."""

  record: CommandRecord
  # False when the record was replayed: its event already exists.
  fresh: bool = True
  intervention: Intervention | None = None
  # Settled by the recovery rule, not by its effect.
  recovered: bool = False


class ModeratorCommandService:
  """Serializes, validates, applies and records moderator commands."""

  def __init__(self, *, runner: DebateRunner, connect: Connect) -> None:
    self._runner = runner
    self._connect = connect
    self._locks: dict[str, asyncio.Lock] = {}
    # Strong references: a running command is never garbage-collected.
    self._in_flight: set[asyncio.Task[CommandRecord]] = set()

  async def handle(
    self, debate_id: str, command: ModeratorCommand
  ) -> CommandRecord:
    """Apply the command and return its settled record. Cancelling the
    caller only stops waiting: the command still runs and settles."""
    task = asyncio.create_task(self._run(debate_id, command))
    self._in_flight.add(task)
    task.add_done_callback(self._finished)
    return await asyncio.shield(task)

  async def shutdown(self, *, timeout: float = SHUTDOWN_TIMEOUT_S) -> None:
    """Wait up to `timeout` seconds for the commands in flight, then
    cancel the rest; each settles its pending record (see the module
    docstring) before it ends, or leaves it to startup recovery."""
    if self._in_flight:
      _, late = await asyncio.wait(set(self._in_flight), timeout=timeout)
      for task in late:
        task.cancel()
      await asyncio.gather(*late, return_exceptions=True)
    await self.flush_traces()

  async def flush_traces(self) -> None:
    """Wait for the `moderator_command` events scheduled so far."""
    await self._runner.flush_traces()

  def _finished(self, task: asyncio.Task[CommandRecord]) -> None:
    self._in_flight.discard(task)
    if task.cancelled():
      return
    error = task.exception()
    if error is not None:
      logger.error('Moderator command failed', exc_info=error)

  async def _run(
    self, debate_id: str, command: ModeratorCommand
  ) -> CommandRecord:
    lock = self._locks.setdefault(debate_id, asyncio.Lock())
    async with lock:
      conn = await self._connect()
      try:
        outcome = await self._handle(conn, debate_id, command)
        if outcome.fresh:
          self._trace(command, outcome)
        return outcome.record
      finally:
        await conn.close()

  def _trace(self, command: ModeratorCommand, outcome: _Outcome) -> None:
    """Schedule the `moderator_command` event (written in the
    background, so the ack never waits for it); never raises."""
    record = outcome.record
    if record.code == 'debate_not_found':
      return
    try:
      intervention = outcome.intervention
      payload: dict[str, Any] = {
        'command_id': record.command_id,
        'type': record.type,
        'outcome': record.status,
        'code': record.code,
        'expected_status': None
        if command.expected_status is None
        else command.expected_status.value,
        'received_at': record.created_at.isoformat(),
        'settled_at': record.settled_at.isoformat(),
        'recovered': outcome.recovered,
      }
      payload.update(
        (key, record.payload[key])
        for key in TRACED_PAYLOAD_KEYS
        if key in record.payload
      )
      self._runner.trace_later(
        record.debate_id,
        [
          {
            'kind': 'moderator_command',
            # Without a row, the latest round when it is written.
            'round_number': None
            if intervention is None
            else intervention.round_number or None,
            'current_round': intervention is None,
            'intervention_id': None
            if intervention is None
            else intervention.id,
            'agent_id': MODERATOR_SPEAKER_ID,
            'payload': payload,
          }
        ],
      )
    except Exception:
      logger.warning(
        'Moderator command trace event not recorded',
        extra={'event': 'trace.write_failed', 'trace_kind': 'command'},
        exc_info=True,
      )

  async def _handle(
    self,
    conn: aiosqlite.Connection,
    debate_id: str,
    command: ModeratorCommand,
  ) -> _Outcome:
    commands = SqliteModeratorCommandRepository(conn)
    command_id = command.command_id
    received = utc_now()
    if command_id is not None:
      stored = await commands.get(debate_id, command_id)
      if stored is not None:
        return _Outcome(stored, fresh=False)
      leftover = await commands.pending(debate_id, command_id)
      if leftover is not None:
        # Under the lock no task of this process still owns it.
        return _Outcome(
          await self._settle_leftover(conn, commands, leftover),
          recovered=True,
        )
    debate = await SqliteDebateRepository(conn).get(debate_id)
    if debate is None:
      return _Outcome(_record(debate_id, command, received, 'debate_not_found'))
    if (
      command.expected_status is not None
      and command.expected_status is not debate.status
    ):
      return _Outcome(
        await self._settle(
          commands, _record(debate_id, command, received, 'stale_command')
        )
      )
    pending = command_id is not None and (
      command.type in TASK_COMMANDS
      or (
        command.type == 'moderator_message'
        and self._runner.is_running(debate_id)
      )
    )
    if not pending:
      return await self._effect(commands, debate_id, command, received)
    assert command_id is not None
    recorded = PendingCommand(
      debate_id=debate_id,
      command_id=command_id,
      type=command.type,
      payload=command.payload,
      observed_status=debate.status,
      created_at=received,
    )
    await commands.insert_pending(recorded)
    try:
      return await self._effect(commands, debate_id, command, received)
    except BaseException:
      # Raised or cancelled (shutdown): settle it as recovery would.
      try:
        settled = await self._settle_leftover(conn, commands, recorded)
        self._trace(command, _Outcome(settled, recovered=True))
      except Exception:
        logger.exception(
          'Debate %s: %s command %s left pending for startup recovery',
          debate_id,
          command.type,
          command_id,
        )
      raise

  async def _effect(
    self,
    commands: SqliteModeratorCommandRepository,
    debate_id: str,
    command: ModeratorCommand,
    received: datetime,
  ) -> _Outcome:
    """Apply the validated command and settle its outcome."""
    command_id = command.command_id
    accepted = _record(debate_id, command, received, None)
    # Recorded by the runner in the effect's transaction when accepted.
    in_effect = None if command_id is None else accepted
    message: str | None = None
    intervention: Intervention | None = None
    if command.type in ('moderator_message', 'change_topic'):
      code, message, intervention = await self._moderate(
        debate_id, command, in_effect
      )
    elif command.type == 'set_budget':
      code, message = await self._set_budget(debate_id, command, in_effect)
    else:
      code = await self._apply(debate_id, command)
      if code is None:
        return _Outcome(
          await self._settle(
            commands, _record(debate_id, command, received, None)
          )
        )
    if code is None:
      if command_id is None:
        return _Outcome(accepted, intervention=intervention)
      written = await commands.get(debate_id, command_id)
      assert written is not None, 'recorded with its effect'
      return _Outcome(written, intervention=intervention)
    return _Outcome(
      await self._settle(
        commands, _record(debate_id, command, received, code, message)
      )
    )

  async def _settle(
    self, commands: SqliteModeratorCommandRepository, record: CommandRecord
  ) -> CommandRecord:
    """Store the outcome (or settle its pending record) and return it:
    the stored one when the id is already settled, `debate_not_found`
    when the debate (and so every record of it) is gone."""
    if record.command_id is None:
      return record
    try:
      await commands.add(record)
    except DuplicateCommandError:
      # The lock rules out a duplicate of this service: another process.
      stored = await commands.get(record.debate_id, record.command_id)
      return record if stored is None else stored
    except DebateNotFoundError:
      return record.model_copy(
        update={
          'status': 'rejected',
          'code': 'debate_not_found',
          'message': REJECTION_MESSAGES['debate_not_found'],
        }
      )
    return record

  async def _settle_leftover(
    self,
    conn: aiosqlite.Connection,
    commands: SqliteModeratorCommandRepository,
    pending: PendingCommand,
  ) -> CommandRecord:
    """Settle a pending record whose effect is no longer awaited, from
    the persisted debate status (the startup recovery rule)."""
    debate = await SqliteDebateRepository(conn).get(pending.debate_id)
    status = None if debate is None else debate.status
    return await self._settle(commands, settled_command(pending, status))

  async def _moderate(
    self,
    debate_id: str,
    command: ModeratorCommand,
    record: CommandRecord | None,
  ) -> tuple[str | None, str | None, Intervention | None]:
    """Apply a moderator message or topic change: `(None, None, row)`
    when accepted, else the rejection code and its specific message (or
    `None` for the code's default), and no row."""
    parse = (
      parse_moderator_message
      if command.type == 'moderator_message'
      else parse_topic_change
    )
    try:
      stored = await self._runner.moderate(
        debate_id, parse(command.payload), command=record
      )
    except ModeratorInputRejectedError as error:
      return error.code, error.message, None
    except DebateNotFoundError:
      return 'debate_not_found', None, None
    return None, None, stored

  async def _set_budget(
    self,
    debate_id: str,
    command: ModeratorCommand,
    record: CommandRecord | None,
  ) -> tuple[str | None, str | None]:
    """Apply a budget change; same result shape as `_moderate`."""
    try:
      amount = parse_budget(command.payload, cap=self._runner.max_budget_eur)
      await self._runner.set_budget(
        debate_id, amount, command_id=command.command_id, command=record
      )
    except ModeratorInputRejectedError as error:
      return error.code, error.message
    except DebateNotFoundError:
      return 'debate_not_found', None
    return None, None

  async def _apply(
    self, debate_id: str, command: ModeratorCommand
  ) -> str | None:
    """Apply the command; the rejection code, or `None` when accepted."""
    runner = self._runner
    if command.type == 'stop':
      stopped = await runner.stop(debate_id)
      return None if stopped else 'not_running'
    if command.type == 'pause':
      paused = await runner.pause(debate_id)
      return None if paused else 'not_running'
    if command.type == 'end_round':
      try:
        ended = await runner.end_round(debate_id)
      except DebateNotFoundError:
        return 'debate_not_found'
      return None if ended else 'not_running'
    actions = {
      'start': runner.start,
      'resume': runner.resume,
      'retry_verification': runner.retry_verification,
      'skip_verification': runner.skip_verification,
    }
    try:
      await actions[command.type](debate_id)
    except DebateAlreadyRunningError:
      return 'already_running'
    except DebateNotStartableError:
      return 'not_startable'
    except DebateNotAwaitingVerificationError:
      return 'not_awaiting_verification'
    except DebateNotResumableError:
      return 'not_resumable'
    except DebateBudgetExhaustedError:
      return 'budget_exhausted'
    except DebateNotFoundError:
      return 'debate_not_found'
    await runner.wait_status_change(debate_id)
    return None


def _record(
  debate_id: str,
  command: ModeratorCommand,
  received: datetime,
  code: str | None,
  message: str | None = None,
) -> CommandRecord:
  """The settled outcome: accepted when `code` is `None`."""
  return CommandRecord(
    debate_id=debate_id,
    command_id=command.command_id,
    type=command.type,
    payload=command.payload,
    status='accepted' if code is None else 'rejected',
    code=code,
    message=None if code is None else message or REJECTION_MESSAGES[code],
    created_at=received,
    settled_at=utc_now(),
  )
