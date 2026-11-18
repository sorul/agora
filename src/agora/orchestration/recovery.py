"""Startup reconciliation of debates left `running` by a crash.

A clean shutdown stops every debate (`stopped`/`server_shutdown`), so a
debate still `running` when the process starts was cut off by an
unexpected termination (`kill -9`, power loss, a crash). Before the API
serves requests, each one is reconciled in its own transaction:

- its open round becomes `cancelled`;
- its `pending` ledger rows become `incomplete`, keeping their worst-case
  estimate (the partial output is unknown), so budgets never under-count;
- its `pending` round verifications become `failed` with error
  `interrupted` (never resumed, so never duplicated);
- its status becomes `interrupted` with reason `server_crash`.

Completed interventions and costs are kept and generation is never
resumed. The LangGraph checkpoint (thread id = debate id) is compared with
the persisted interventions: a disagreement is logged and noted in the
reason as `server_crash:checkpoint_mismatch`. Only `running` debates are
touched, so running it again changes nothing.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver

from agora.debate.models import DebateStatus
from agora.orchestration.events import EventSink
from agora.shared.types import utc_now

logger = logging.getLogger(__name__)

CRASH_REASON = 'server_crash'
MISMATCH_REASON = f'{CRASH_REASON}:checkpoint_mismatch'
INTERRUPTED_MESSAGE = (
  'El debate se interrumpió por un cierre inesperado del servidor.'
)


class RecoveryStore(Protocol):
  """Persistence operations needed to reconcile crashed debates."""

  async def running_debate_ids(self) -> list[str]: ...

  async def max_sequence(self, debate_id: str) -> int:
    """Highest persisted intervention sequence, 0 when none."""
    ...

  async def mark_interrupted(
    self, debate_id: str, *, reason: str, ended_at: datetime
  ) -> bool:
    """In one transaction, if the debate is still `running`: cancel its
    running rounds, turn its pending ledger rows into incomplete ones,
    fail its pending round verifications (error `interrupted`) and set
    status `interrupted`. False when it was no longer running."""
    ...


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
  """Reconcile every `running` debate; see the module docstring."""
  recovered: list[RecoveredDebate] = []
  for debate_id in await store.running_debate_ids():
    persisted = await store.max_sequence(debate_id)
    next_sequence = await _checkpoint_next_sequence(checkpointer, debate_id)
    consistent = (
      persisted == 0
      if next_sequence is None
      else next_sequence == persisted + 1
    )
    reason = CRASH_REASON if consistent else MISMATCH_REASON
    if not consistent:
      logger.warning(
        'Debate %s: checkpoint next_sequence=%s but %s interventions stored',
        debate_id,
        next_sequence,
        persisted,
      )
    if not await store.mark_interrupted(
      debate_id, reason=reason, ended_at=utc_now()
    ):
      continue
    logger.warning('Debate %s was interrupted by a crash', debate_id)
    await sink.publish(
      'debate.status',
      debate_id,
      {
        'status': DebateStatus.INTERRUPTED.value,
        'reason': reason,
        'message': INTERRUPTED_MESSAGE,
      },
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
