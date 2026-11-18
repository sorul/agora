"""Moderator commands: one serialized entry point in front of the runner.

`ModeratorCommandService.handle` applies one `ModeratorCommand` and
returns its settled `CommandRecord`. It adds no second orchestration:
the `DebateRunner` still owns the tasks and the status outcomes; the
service only orders, validates, deduplicates and records commands.

- Ordering: one asyncio lock per debate serializes every command of that
  debate, from any connection, in arrival order (no concurrent start or
  resume of the same debate).
- Dedupe: a command with a `command_id` already recorded for the debate
  returns the stored record unchanged and is not applied again; this is
  checked under the lock, so concurrent duplicates also apply once.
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
  `DebateRunner.set_budget`).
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
- Recording: only commands with an id are stored (`moderator_commands`),
  after they settle; a debate that does not exist has nothing to attach
  a record to. A crash between applying and recording loses the record,
  and a retried duplicate is then validated afresh (it can no longer
  apply twice: the status already moved on).
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable

import aiosqlite

from agora.debate.budget import parse_budget
from agora.debate.commands import CommandRecord, ModeratorCommand
from agora.debate.errors import (
  DebateNotFoundError,
  DuplicateCommandError,
  ModeratorInputRejectedError,
)
from agora.debate.moderation import parse_moderator_message, parse_topic_change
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

Connect = Callable[[], Awaitable[aiosqlite.Connection]]

REJECTION_MESSAGES: dict[str, str] = {
  'debate_not_found': 'El debate no existe.',
  'invalid_message': (
    'Mensaje no válido: se espera JSON con "type" igual a "start", "stop",'
    ' "pause", "resume", "retry_verification", "skip_verification",'
    ' "moderator_message", "change_topic" o "set_budget".'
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
}


class ModeratorCommandService:
  """Serializes, validates, applies and records moderator commands."""

  def __init__(self, *, runner: DebateRunner, connect: Connect) -> None:
    self._runner = runner
    self._connect = connect
    self._locks: dict[str, asyncio.Lock] = {}

  async def handle(
    self, debate_id: str, command: ModeratorCommand
  ) -> CommandRecord:
    lock = self._locks.setdefault(debate_id, asyncio.Lock())
    async with lock:
      conn = await self._connect()
      try:
        return await self._handle(conn, debate_id, command)
      finally:
        await conn.close()

  async def _handle(
    self,
    conn: aiosqlite.Connection,
    debate_id: str,
    command: ModeratorCommand,
  ) -> CommandRecord:
    commands = SqliteModeratorCommandRepository(conn)
    if command.command_id is not None:
      stored = await commands.get(debate_id, command.command_id)
      if stored is not None:
        return stored
    received = utc_now()
    debate = await SqliteDebateRepository(conn).get(debate_id)
    message: str | None = None
    if debate is None:
      code: str | None = 'debate_not_found'
    elif (
      command.expected_status is not None
      and command.expected_status is not debate.status
    ):
      code = 'stale_command'
    elif command.type in ('moderator_message', 'change_topic'):
      code, message = await self._moderate(debate_id, command)
    elif command.type == 'set_budget':
      code, message = await self._set_budget(debate_id, command)
    else:
      code = await self._apply(debate_id, command)
    record = CommandRecord(
      debate_id=debate_id,
      command_id=command.command_id,
      type=command.type,
      payload=command.payload,
      status='accepted' if code is None else 'rejected',
      code=code,
      message=(None if code is None else message or REJECTION_MESSAGES[code]),
      created_at=received,
      settled_at=utc_now(),
    )
    if debate is not None and command.command_id is not None:
      # The lock rules out a concurrent duplicate of this service; a
      # second process would lose the race here and keep its own ack.
      with contextlib.suppress(DuplicateCommandError, DebateNotFoundError):
        await commands.add(record)
    return record

  async def _moderate(
    self, debate_id: str, command: ModeratorCommand
  ) -> tuple[str | None, str | None]:
    """Apply a moderator message or topic change: `(None, None)` when
    accepted, else the rejection code and its specific message (or
    `None` for the code's default)."""
    parse = (
      parse_moderator_message
      if command.type == 'moderator_message'
      else parse_topic_change
    )
    try:
      await self._runner.moderate(debate_id, parse(command.payload))
    except ModeratorInputRejectedError as error:
      return error.code, error.message
    except DebateNotFoundError:
      return 'debate_not_found', None
    return None, None

  async def _set_budget(
    self, debate_id: str, command: ModeratorCommand
  ) -> tuple[str | None, str | None]:
    """Apply a budget change; same result shape as `_moderate`."""
    try:
      amount = parse_budget(command.payload, cap=self._runner.max_budget_eur)
      await self._runner.set_budget(
        debate_id, amount, command_id=command.command_id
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
