"""Reusable annotated types for domain models."""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, StringConstraints

NonEmptyStr = Annotated[
  str, StringConstraints(strip_whitespace=True, min_length=1)
]


def _to_utc(value: datetime) -> datetime:
  return value.astimezone(UTC)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]


def utc_now() -> datetime:
  """Current time as a timezone-aware UTC datetime."""
  return datetime.now(UTC)
