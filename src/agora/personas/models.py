"""Personas domain models.

Spokespeople are fictional characters: they speak for a party's programme
but never impersonate real politicians.
"""

from pydantic import BaseModel, ConfigDict

from agora.shared.types import NonEmptyStr


class Party(BaseModel):
  """A Spanish political party taking part in debates."""

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  name: NonEmptyStr
  acronym: NonEmptyStr


class Spokesperson(BaseModel):
  """The fictional spokesperson representing one party."""

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  party_id: NonEmptyStr
  display_name: NonEmptyStr
  communication_style: str
  rhetorical_traits: tuple[str, ...] = ()
