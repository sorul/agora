"""Errors raised by debate ports, independent of any adapter."""

from agora.debate.models import DebateStatus


class DebateNotFoundError(LookupError):
  """The referenced debate does not exist."""


class DuplicateInterventionError(ValueError):
  """An intervention with the same id or debate sequence already exists."""


class UnknownPartyError(LookupError):
  """A debate references parties that are not registered."""


class DuplicateRoundError(ValueError):
  """The round number was already started for this debate."""


class RoundNotFoundError(LookupError):
  """The referenced round does not exist."""


class InvalidStatusTransitionError(ValueError):
  """The debate lifecycle does not allow moving `source` to `target`."""

  def __init__(
    self, debate_id: str, source: DebateStatus, target: DebateStatus
  ) -> None:
    super().__init__(
      f'debate {debate_id} cannot go from {source.value} to {target.value}'
    )
    self.debate_id = debate_id
    self.source = source
    self.target = target


class DuplicateCommandError(ValueError):
  """A moderator command with the same id was already recorded."""


class ModeratorInputRejectedError(ValueError):
  """A moderator message or topic change cannot be applied.

  `code` is the command rejection code (`invalid_payload`,
  `invalid_recipient`, `invalid_reference`, `not_running`); `message`
  is a specific Spanish explanation, or `None` for the code's default.
  """

  def __init__(self, code: str, message: str | None = None) -> None:
    super().__init__(code if message is None else f'{code}: {message}')
    self.code = code
    self.message = message
