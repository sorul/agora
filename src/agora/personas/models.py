"""Personas domain models.

Spokespeople are fictional characters: they speak for a party's programme
but never impersonate real politicians.
"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from agora.shared.types import NonEmptyStr

Acronym = Annotated[str, StringConstraints(pattern=r'^[A-Z]{2,5}$')]
"""Two to five uppercase letters; used verbatim in `@ACRONYM` mentions."""


class Party(BaseModel):
  """A political party taking part in debates."""

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  name: NonEmptyStr
  acronym: Acronym
  description: str = ''
  is_fictional: bool = True


class Spokesperson(BaseModel):
  """The fictional spokesperson representing one party.

  `model` optionally overrides the default LLM model for this speaker.
  """

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  party_id: NonEmptyStr
  display_name: NonEmptyStr
  communication_style: str
  rhetorical_traits: tuple[str, ...] = ()
  model: str | None = None


class Participant(BaseModel):
  """A party together with the spokesperson who speaks for it."""

  model_config = ConfigDict(frozen=True)

  party: Party
  spokesperson: Spokesperson
