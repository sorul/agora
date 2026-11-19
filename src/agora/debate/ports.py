"""Ports of the debate feature, implemented by outbound adapters."""

from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Protocol

from agora.debate.commands import CommandRecord, PendingCommand
from agora.debate.models import (
  Debate,
  DebateStatus,
  Intervention,
  Round,
  RoundStatus,
)


class DebateRepository(Protocol):
  """Persistence of debates and their ordered interventions.

  `add` raises `UnknownPartyError` when a party is not registered, so a
  debate can only involve the parties that were selected from the catalog.
  """

  async def add(self, debate: Debate) -> None: ...

  async def get(self, debate_id: str) -> Debate | None: ...

  async def update_status(
    self,
    debate_id: str,
    status: DebateStatus,
    *,
    reason: str | None = None,
  ) -> None:
    """Set the status and replace the reason (cleared when omitted).

    The move is checked atomically against the persisted status with
    `agora.debate.lifecycle`: an invalid one raises
    `InvalidStatusTransitionError` and changes nothing.
    """
    ...

  async def append_intervention(self, intervention: Intervention) -> None: ...

  async def insert_intervention(self, intervention: Intervention) -> None:
    """Like `append_intervention`, without committing: only inside a
    caller-owned `UnitOfWork.transaction`, which commits or rolls back."""
    ...

  async def set_intervention_event_seq(
    self, intervention_id: str, event_seq: int
  ) -> None:
    """Record the `seq` of the event that announced the intervention."""
    ...

  async def list_interventions(
    self,
    debate_id: str,
    *,
    after_sequence: int | None = None,
    limit: int | None = None,
  ) -> list[Intervention]: ...


class UnitOfWork(Protocol):
  """Groups no-commit repository writes into one short transaction.

  `transaction()` commits the block's writes together when it ends
  normally and rolls all of them back on any exception (cancellation
  included). It is not reentrant: opening one inside another raises.
  The block holds only SQL writes, never an LLM call or an event
  publication.
  """

  def transaction(self) -> AbstractAsyncContextManager[None]: ...


class RoundRepository(Protocol):
  """Lifecycle of the numbered rounds of a debate."""

  async def start_round(
    self,
    debate_id: str,
    number: int,
    *,
    started_at: datetime | None = None,
  ) -> Round: ...

  async def complete_round(
    self,
    debate_id: str,
    number: int,
    *,
    status: RoundStatus = RoundStatus.COMPLETED,
    ended_at: datetime | None = None,
  ) -> None:
    """Close a round as `completed` or `cancelled`."""
    ...

  async def reopen_round(self, debate_id: str, number: int) -> None:
    """Set a round back to `running` (a resumed debate continues it);
    `RoundNotFoundError` when it does not exist."""
    ...

  async def list_rounds(self, debate_id: str) -> list[Round]: ...


class ModeratorCommandRepository(Protocol):
  """Moderator commands, unique per debate and command id: settled, or
  pending while their task effect runs."""

  async def get(self, debate_id: str, command_id: str) -> CommandRecord | None:
    """The settled command (a pending one is not returned)."""
    ...

  async def pending(
    self, debate_id: str, command_id: str
  ) -> PendingCommand | None: ...

  async def pending_commands(self) -> list[PendingCommand]: ...

  async def insert_pending(self, command: PendingCommand) -> None:
    """Record a command before its effect (committed);
    `DuplicateCommandError` when the id is already recorded."""
    ...

  async def add(self, record: CommandRecord) -> None:
    """Store a settled command with an id, or settle its pending row
    (committed); `DuplicateCommandError` when the id was already settled
    for that debate."""
    ...

  async def save(self, record: CommandRecord) -> None:
    """`add` without committing, inside a caller-owned transaction."""
    ...
