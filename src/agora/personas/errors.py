"""Errors raised by persona ports, independent of any adapter."""


class PartyNotFoundError(LookupError):
  """The party does not exist or has no spokesperson."""


class PartyConflictError(ValueError):
  """Another party already uses the same acronym."""


class SpokespersonConflictError(ValueError):
  """The party already has a different spokesperson."""
