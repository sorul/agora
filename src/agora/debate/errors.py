"""Errors raised by debate ports, independent of any adapter."""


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
