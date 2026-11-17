"""Errors raised by debate ports, independent of any adapter."""


class DebateNotFoundError(LookupError):
  """The referenced debate does not exist."""


class DuplicateInterventionError(ValueError):
  """An intervention with the same id or debate sequence already exists."""
