"""Moderator commands sent over the debate WebSocket, and their outcome.

A command may carry a client-generated `command_id` (1-64 characters of
`[A-Za-z0-9_-]`): the outcome of a command with an id is recorded once
and a duplicate id replays it without applying the command again. Legacy
commands without an id are applied and never recorded. `expected_status`
makes the command conditional on the persisted status (`stale_command`
otherwise). `payload` carries the arguments of `moderator_message`
(`text`, `addressed_to`, `message_kind`, `refers_to_intervention_id`) and
`change_topic` (`topic`), validated by `agora.debate.moderation`, and
`set_budget` (`max_cost_eur`), validated by `agora.debate.budget`; the
other commands (`end_round` among them) ignore it.

A command whose effect runs a task (start, stop, pause, resume, end_round,
the verification decisions, a message that cuts the turn in progress) is
first stored as a `PendingCommand` and settled once the effect is
persisted; startup recovery settles what a crash left pending
(`COMMAND_INTERRUPTED` when the effect cannot be confirmed).
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agora.debate.models import DebateStatus
from agora.shared.types import NonEmptyStr, UtcDatetime

CommandType = Literal[
  'start',
  'stop',
  'pause',
  'resume',
  'retry_verification',
  'skip_verification',
  'moderator_message',
  'change_topic',
  'set_budget',
  'end_round',
]
COMMAND_TYPES: tuple[CommandType, ...] = (
  'start',
  'stop',
  'pause',
  'resume',
  'retry_verification',
  'skip_verification',
  'moderator_message',
  'change_topic',
  'set_budget',
  'end_round',
)
CommandStatus = Literal['accepted', 'rejected']
COMMAND_INTERRUPTED = 'command_interrupted'
COMMAND_INTERRUPTED_MESSAGE = (
  'El servidor se reinició antes de confirmar el comando; revisa el estado'
  ' del debate.'
)
COMMAND_ID_PATTERN = r'^[A-Za-z0-9_-]{1,64}$'


class ModeratorCommand(BaseModel):
  # Unknown keys are ignored, as legacy clients may send them.
  model_config = ConfigDict(frozen=True, extra='ignore')

  type: CommandType
  command_id: str | None = Field(
    default=None, pattern=COMMAND_ID_PATTERN, strict=True
  )
  payload: dict[str, Any] = Field(default_factory=dict)
  expected_status: DebateStatus | None = None


class CommandRecord(BaseModel):
  """The settled outcome of one command (`code`/`message` when rejected;
  `message` is Spanish). `command_id` is `None` for legacy commands, which
  are never stored."""

  model_config = ConfigDict(frozen=True)

  debate_id: NonEmptyStr
  command_id: str | None
  type: CommandType
  payload: dict[str, Any] = Field(default_factory=dict)
  status: CommandStatus
  code: str | None = None
  message: str | None = None
  created_at: UtcDatetime
  settled_at: UtcDatetime


class PendingCommand(BaseModel):
  """A command recorded before its task effect, not settled yet.
  `observed_status` is the persisted debate status the command was
  validated against, which recovery compares with the status a crash
  left behind."""

  model_config = ConfigDict(frozen=True)

  debate_id: NonEmptyStr
  command_id: str
  type: CommandType
  payload: dict[str, Any] = Field(default_factory=dict)
  observed_status: DebateStatus | None = None
  created_at: UtcDatetime
