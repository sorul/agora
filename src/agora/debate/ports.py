"""Ports of the debate feature, implemented by outbound adapters."""

from collections.abc import Collection, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Protocol

from agora.debate.challenges import Challenge
from agora.debate.commands import CommandRecord, PendingCommand
from agora.debate.models import (
  Debate,
  DebateStatus,
  HistoryPage,
  HistoryQuery,
  Intervention,
  Round,
  RoundStatus,
)
from agora.debate.questions import DirectedQuestion
from agora.debate.repetition import RepetitionFlag
from agora.debate.summaries import MemorySummaryRecord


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
  ) -> list[DirectedQuestion]:
    """Set the status and replace the reason (cleared when omitted).

    The move is checked atomically against the persisted status with
    `agora.debate.lifecycle`: an invalid one raises
    `InvalidStatusTransitionError` and changes nothing. A terminal
    status settles the debate's pending directed questions in the same
    commit (`agora.debate.questions.TERMINAL_OUTCOMES`) and returns
    exactly those (empty otherwise), for the caller to announce.
    """
    ...

  async def rename(self, debate_id: str, title: str) -> Debate | None:
    """Set the title (any status); `None` when the debate is unknown."""
    ...

  async def delete(
    self, debate_id: str, *, statuses: Collection[DebateStatus]
  ) -> bool:
    """Delete the debate and every row it owns in one transaction, only
    while its persisted status is one of `statuses`. Shared rows
    (documents, parties, caches) and other debates stay. False when
    nothing was deleted (unknown debate or another status)."""
    ...

  async def list_history(self, query: HistoryQuery) -> HistoryPage:
    """A bounded, filtered and sorted page of debate summaries."""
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


class DirectedQuestionRepository(Protocol):
  """Directed moderator questions (see `agora.debate.questions`).

  `insert` and `answer` never commit: they run inside a caller-owned
  `UnitOfWork.transaction`. Terminal outcomes are written by
  `DebateRepository.update_status` with the terminal status itself.
  """

  async def insert(self, question: DirectedQuestion) -> DirectedQuestion:
    """Store a new question; returns it with its `id`."""
    ...

  async def answer(
    self,
    question_id: int,
    response_intervention_id: str,
    *,
    debate_id: str,
    speaker: str,
  ) -> DirectedQuestion | None:
    """Mark a pending question of `debate_id` addressed to `speaker`
    answered; `None` (nothing marked) when no such question matches."""
    ...

  async def list_for_debate(self, debate_id: str) -> list[DirectedQuestion]: ...

  async def pending(self, debate_id: str) -> list[DirectedQuestion]:
    """Pending questions, oldest first."""
    ...

  async def get_many(self, ids: Sequence[int]) -> list[DirectedQuestion]: ...

  async def settle_terminal(self) -> list[DirectedQuestion]:
    """Settle every pending question of a terminal debate (committed)."""
    ...


class ChallengeRepository(Protocol):
  """Direct challenges between parties (see `agora.debate.challenges`).

  Every write is no-commit: it runs inside a caller-owned
  `UnitOfWork.transaction` (the turn's, or the topic change's).
  """

  async def insert(self, challenge: Challenge) -> Challenge:
    """Store a new challenge; returns it with its `id`."""
    ...

  async def resolve(
    self,
    ids: Sequence[int],
    intervention_id: str,
    *,
    debate_id: str,
    round_number: int,
  ) -> list[Challenge]:
    """Mark the pending ones of `ids` answered by `intervention_id`; the
    updated challenges (only those that were still pending)."""
    ...

  async def expire(
    self, debate_id: str, *, created_before_round: int, round_number: int
  ) -> list[Challenge]:
    """Expire the pending challenges created before the given round."""
    ...

  async def drop_pending(
    self, debate_id: str, *, reason: str, round_number: int | None
  ) -> list[Challenge]:
    """Drop every pending challenge of the debate with `reason`."""
    ...

  async def drop(
    self,
    ids: Sequence[int],
    *,
    debate_id: str,
    reason: str,
    round_number: int,
  ) -> list[Challenge]:
    """Drop the pending ones of `ids` with `reason`; the updated ones."""
    ...

  async def list_for_debate(self, debate_id: str) -> list[Challenge]: ...

  async def pending(self, debate_id: str) -> list[Challenge]:
    """Pending challenges, oldest first."""
    ...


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


class MemorySummaryRepository(Protocol):
  """Versions of a debate's memory summary (`agora.debate.summaries`).

  `add` is no-commit: it runs inside a caller-owned
  `UnitOfWork.transaction`.
  """

  async def add(self, record: MemorySummaryRecord) -> None: ...

  async def latest(self, debate_id: str) -> MemorySummaryRecord | None:
    """The highest version, whatever its status."""
    ...

  async def latest_valid(self, debate_id: str) -> MemorySummaryRecord | None:
    """The highest `valid` version."""
    ...

  async def list_for_debate(self, debate_id: str) -> list[MemorySummaryRecord]:
    """Every version, oldest first."""
    ...


class RepetitionFlagRepository(Protocol):
  """Repetition flags of party turns (`agora.debate.repetition`).

  `add` is no-commit: it runs inside the short transaction written after
  the flagged turn was persisted.
  """

  async def add(self, flag: RepetitionFlag) -> RepetitionFlag:
    """Store a flag; returns it with its `id`."""
    ...

  async def for_intervention(
    self, debate_id: str, intervention_id: str
  ) -> list[RepetitionFlag]: ...

  async def list_for_debate(self, debate_id: str) -> list[RepetitionFlag]:
    """Every flag of the debate, oldest first."""
    ...
