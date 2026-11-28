"""Startup reconciliation of debates left `running` by a crash.

A clean shutdown stops every debate (`stopped`/`server_shutdown`), so a
debate still `running` when the process starts was cut off by an
unexpected termination (`kill -9`, power loss, a crash). Before the API
serves requests, each one is reconciled in its own transaction:

- its open round becomes `cancelled`;
- its `pending` ledger rows become `incomplete`, keeping their worst-case
  estimate (the partial output is unknown), so budgets never under-count;
- its `pending` round verifications (and their `pending` attempt rows)
  become `failed` with error `interrupted` (never resumed, so never
  duplicated);
- its status becomes `interrupted` with reason `server_crash`, unless the
  crash hit a round verification (see below).

A crash during a round verification, the first attempt or a moderator
retry, must never let the debate advance past that round. The rule is
structural, so it holds whichever run was cut off: when the debate has no
`running` round, its highest round is `completed` and that round's
verification is not settled (`pending`, `failed` or `paused`), the
debate becomes `awaiting_verification` with reason `verification_failed`
instead, and the moderator can retry or skip the verification after the
restart. A crash after a verification completed but before the next
round opened still yields `interrupted`.

A debate left `pausing` (the crash hit while a moderator pause was
cancelling its task) becomes `paused`, keeping its reason
(`moderator_pause` when it had none); its pending ledger rows and
verifications are settled as above and its rounds are left as they are,
for the moderator's resume. It is never resumed automatically.

Completed interventions and costs are kept and generation is never
resumed. The LangGraph checkpoint (thread id = debate id) is compared with
the persisted interventions: a disagreement is logged and noted in the
reason as `server_crash:checkpoint_mismatch`. Moderator rows (messages,
topic changes) may be persisted while a run is between turns or after
the turn in progress, without the checkpoint knowing them, so the
checkpoint agrees when its `next_sequence` lies between the highest
party turn + 1 and the highest row of any kind + 1. Only `running` and
`pausing` debates are touched, so running it again changes nothing.

Right after it, `settle_pending_commands` settles every moderator
command a crash left `pending` (recorded before a task effect, see
`orchestration.commands`), from the reconciled debate status and the
status the command was validated against (`observed_status`). Nothing
is resumed or re-applied; a command is `accepted` only when the
persisted state shows its effect, otherwise `rejected` with
`command_interrupted`:

- `start`, `resume`, `retry_verification`, `skip_verification`: the
  observed status was one the command launches from (`created`;
  `paused`/`interrupted`; `awaiting_verification`) and the status has
  changed since. From those statuses no task runs and every other
  status change is a command serialized behind this one, so a change
  can only come from this command's launch. A run cut off before its
  first status write, or one that came back to the same status (an
  `interrupted` debate resumed and interrupted again), is not confirmed.
- `pause`: the debate is `paused` (a cut-off `pausing` was completed
  above) and it was `running`, `pausing` or `paused` when validated.
- `stop`: the debate is `stopped` and was not terminal when validated.
- `moderator_message`: its pending record is settled in the transaction
  that stores its row, so a pending one means the row was never stored.

Settled commands are no longer pending, so running it again changes
nothing.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver

from agora.debate.commands import (
  COMMAND_INTERRUPTED,
  COMMAND_INTERRUPTED_MESSAGE,
  CommandRecord,
  CommandType,
  PendingCommand,
)
from agora.debate.lifecycle import TERMINAL_STATUSES
from agora.debate.models import MODERATOR_SPEAKER_ID, DebateStatus
from agora.observability.trace import TraceRecorder
from agora.orchestration.events import EventSink
from agora.shared.types import utc_now

logger = logging.getLogger(__name__)

CRASH_REASON = 'server_crash'
MISMATCH_REASON = f'{CRASH_REASON}:checkpoint_mismatch'
AWAITING_REASON = 'verification_failed'
INTERRUPTED_MESSAGE = (
  'El debate se interrumpió por un cierre inesperado del servidor.'
)
PAUSE_REASON = 'moderator_pause'
PAUSED_MESSAGE = (
  'El debate quedó en pausa por un cierre inesperado del servidor mientras'
  ' se pausaba. El moderador puede reanudarlo o detenerlo.'
)
AWAITING_MESSAGE = (
  'Un cierre inesperado del servidor interrumpió la verificación de la '
  'ronda {round}. El debate espera a que el moderador la reintente o '
  'continúe sin verificarla.'
)


class RecoveryStore(Protocol):
  """Persistence operations needed to reconcile crashed debates."""

  async def running_debate_ids(self) -> list[str]: ...

  async def pausing_debate_ids(self) -> list[str]: ...

  async def mark_paused(
    self, debate_id: str, *, default_reason: str, ended_at: datetime
  ) -> str | None:
    """In one transaction, if the debate is still `pausing`: set it
    `paused` (keeping its reason, `default_reason` when it had none) and
    settle its pending ledger rows and verifications like
    `mark_interrupted`. The stored reason, or `None` when it was no longer
    pausing."""
    ...

  async def max_sequence(self, debate_id: str) -> int:
    """Highest persisted intervention sequence, 0 when none."""
    ...

  async def max_party_sequence(self, debate_id: str) -> int:
    """Highest sequence of a party turn (moderator rows excluded), 0
    when none."""
    ...

  async def unsettled_verification_round(self, debate_id: str) -> int | None:
    """The round whose verification a crash cut off: no `running` round,
    the highest round `completed` and its verification `pending`,
    `failed` or `paused`. `None` otherwise."""
    ...

  async def mark_interrupted(
    self,
    debate_id: str,
    *,
    reason: str,
    ended_at: datetime,
    status: DebateStatus = DebateStatus.INTERRUPTED,
  ) -> bool:
    """In one transaction, if the debate is still `running`: cancel its
    running rounds, turn its pending ledger rows into incomplete ones,
    fail its pending round verifications and attempts (error
    `interrupted`) and set `status`. False when it was no longer
    running."""
    ...


class CommandRecoveryStore(Protocol):
  """Persistence operations needed to settle pending commands."""

  async def pending_commands(self) -> list[PendingCommand]: ...

  async def debate_status(self, debate_id: str) -> DebateStatus | None: ...

  async def settle_command(self, record: CommandRecord) -> bool:
    """Settle the pending record (committed); False when it was no
    longer pending."""
    ...


# The statuses each launching command starts a run from.
_LAUNCHED_FROM: dict[CommandType, frozenset[DebateStatus]] = {
  'start': frozenset({DebateStatus.CREATED}),
  'resume': frozenset({DebateStatus.PAUSED, DebateStatus.INTERRUPTED}),
  'retry_verification': frozenset({DebateStatus.AWAITING_VERIFICATION}),
  'skip_verification': frozenset({DebateStatus.AWAITING_VERIFICATION}),
}
_PAUSED = frozenset({DebateStatus.PAUSING, DebateStatus.PAUSED})
_PAUSABLE = frozenset(
  {DebateStatus.RUNNING, DebateStatus.PAUSING, DebateStatus.PAUSED}
)


def command_took_effect(pending: PendingCommand, status: DebateStatus) -> bool:
  """Whether the persisted `status` shows the pending command's effect
  (see the module docstring)."""
  observed = pending.observed_status
  if observed is None:
    return False
  if pending.type == 'stop':
    return status is DebateStatus.STOPPED and observed not in TERMINAL_STATUSES
  if pending.type == 'pause':
    return status in _PAUSED and observed in _PAUSABLE
  sources = _LAUNCHED_FROM.get(pending.type)
  return sources is not None and observed in sources and status is not observed


def settled_command(
  pending: PendingCommand, status: DebateStatus | None
) -> CommandRecord:
  """The outcome of a pending command whose effect can no longer be
  awaited, from the persisted debate `status` (`None`: no debate):
  `accepted` when `command_took_effect`, else `command_interrupted`.
  Shared by startup recovery and `ModeratorCommandService`, so one id
  never gets two different answers."""
  accepted = status is not None and command_took_effect(pending, status)
  return CommandRecord(
    debate_id=pending.debate_id,
    command_id=pending.command_id,
    type=pending.type,
    payload=pending.payload,
    status='accepted' if accepted else 'rejected',
    code=None if accepted else COMMAND_INTERRUPTED,
    message=None if accepted else COMMAND_INTERRUPTED_MESSAGE,
    created_at=pending.created_at,
    settled_at=utc_now(),
  )


# Payload keys of a command copied into its trace event: identifiers and
# options only, never the moderator's text or a topic.
TRACED_PAYLOAD_KEYS = (
  'message_kind',
  'addressed_to',
  'refers_to_intervention_id',
  'max_cost_eur',
)


def command_trace_payload(
  record: CommandRecord,
  *,
  expected_status: DebateStatus | None,
  recovered: bool,
) -> dict[str, Any]:
  """The payload of a settled command's `moderator_command` event."""
  payload: dict[str, Any] = {
    'command_id': record.command_id,
    'type': record.type,
    'outcome': record.status,
    'code': record.code,
    'expected_status': None
    if expected_status is None
    else expected_status.value,
    'received_at': record.created_at.isoformat(),
    'settled_at': record.settled_at.isoformat(),
    'recovered': recovered,
  }
  payload.update(
    (key, record.payload[key])
    for key in TRACED_PAYLOAD_KEYS
    if key in record.payload
  )
  return payload


async def settle_pending_commands(
  store: CommandRecoveryStore,
  trace: TraceRecorder | None = None,
) -> list[CommandRecord]:
  """Settle every pending moderator command; run after
  `reconcile_interrupted_debates`. Returns the records it settled, each
  traced once (`moderator_command`, `recovered`) through `trace`: a
  command already settled is skipped, so a replay adds no event."""
  settled: list[CommandRecord] = []
  for pending in await store.pending_commands():
    status = await store.debate_status(pending.debate_id)
    record = settled_command(pending, status)
    if not await store.settle_command(record):
      continue
    if trace is not None:
      await trace.record(
        record.debate_id,
        'moderator_command',
        agent_id=MODERATOR_SPEAKER_ID,
        payload=command_trace_payload(
          record, expected_status=None, recovered=True
        ),
      )
    logger.warning(
      'Debate %s: pending %s command settled %s after a restart',
      pending.debate_id,
      pending.type,
      record.status,
    )
    settled.append(record)
  return settled


@dataclass(frozen=True)
class RecoveredDebate:
  debate_id: str
  reason: str
  persisted_interventions: int
  checkpoint_next_sequence: int | None


async def reconcile_interrupted_debates(
  store: RecoveryStore,
  checkpointer: BaseCheckpointSaver[Any],
  sink: EventSink,
) -> list[RecoveredDebate]:
  """Reconcile every `running` and `pausing` debate; see the module
  docstring."""
  recovered: list[RecoveredDebate] = []
  for debate_id in await store.pausing_debate_ids():
    reason = await store.mark_paused(
      debate_id, default_reason=PAUSE_REASON, ended_at=utc_now()
    )
    if reason is None:
      continue
    logger.warning('Debate %s was cut off while pausing', debate_id)
    await sink.publish(
      'debate.status',
      debate_id,
      {
        'status': DebateStatus.PAUSED.value,
        'reason': reason,
        'message': PAUSED_MESSAGE,
      },
    )
    recovered.append(
      RecoveredDebate(
        debate_id,
        reason,
        await store.max_sequence(debate_id),
        await _checkpoint_next_sequence(checkpointer, debate_id),
      )
    )
  for debate_id in await store.running_debate_ids():
    persisted = await store.max_sequence(debate_id)
    party = await store.max_party_sequence(debate_id)
    next_sequence = await _checkpoint_next_sequence(checkpointer, debate_id)
    consistent = (
      party == 0
      if next_sequence is None
      else party + 1 <= next_sequence <= persisted + 1
    )
    reason = CRASH_REASON if consistent else MISMATCH_REASON
    awaiting = await store.unsettled_verification_round(debate_id)
    status = DebateStatus.INTERRUPTED
    message = INTERRUPTED_MESSAGE
    if awaiting is not None:
      # The continuation seeds its sequence from storage, not from the
      # checkpoint, so a mismatch does not prevent the decision.
      status = DebateStatus.AWAITING_VERIFICATION
      reason = AWAITING_REASON
      message = AWAITING_MESSAGE.format(round=awaiting)
    if not consistent:
      logger.warning(
        'Debate %s: checkpoint next_sequence=%s but %s interventions stored',
        debate_id,
        next_sequence,
        persisted,
      )
    if not await store.mark_interrupted(
      debate_id, reason=reason, ended_at=utc_now(), status=status
    ):
      continue
    logger.warning('Debate %s was interrupted by a crash', debate_id)
    await sink.publish(
      'debate.status',
      debate_id,
      {'status': status.value, 'reason': reason, 'message': message},
    )
    recovered.append(
      RecoveredDebate(debate_id, reason, persisted, next_sequence)
    )
  return recovered


async def _checkpoint_next_sequence(
  checkpointer: BaseCheckpointSaver[Any], debate_id: str
) -> int | None:
  config: RunnableConfig = {'configurable': {'thread_id': debate_id}}
  checkpoint = await checkpointer.aget_tuple(config)
  if checkpoint is None:
    return None
  value = checkpoint.checkpoint['channel_values'].get('next_sequence')
  return value if isinstance(value, int) else None
