"""Personas domain models.

Spokespeople are simulated characters: they speak for a party but never
impersonate real politicians nor act as its official representatives.
"""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from agora.shared.types import NonEmptyStr

Acronym = Annotated[str, StringConstraints(pattern=r'^[A-Z][A-Z0-9]{1,9}$')]
"""Mention handle: an uppercase letter followed by 1-9 uppercase letters or
digits (`PP`, `PODEMOS`, `D21`); used verbatim in `@ACRONYM` mentions."""

HexColor = Annotated[
  str,
  StringConstraints(pattern=r'^#[0-9A-Fa-f]{6}$'),
  AfterValidator(str.upper),
]
"""`#RRGGBB`, normalized to uppercase."""

PersonaCatalog = Literal['real', 'fictional']
"""Which packaged catalog is seeded and offered for new debates."""


class Party(BaseModel):
  """A political party taking part in debates.

  `color` is application-defined metadata (not official branding); it is
  `None` only for rows stored before colors existed. `catalog_order` is
  the party's position in its catalog, used to list it.
  """

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  name: NonEmptyStr
  acronym: Acronym
  description: str = ''
  is_fictional: bool = True
  color: HexColor | None = None
  catalog_order: int = 0

  def in_catalog(self, catalog: PersonaCatalog) -> bool:
    """Whether the party belongs to `catalog` (by its fictional flag)."""
    return self.is_fictional == (catalog == 'fictional')


class Spokesperson(BaseModel):
  """The simulated spokesperson representing one party.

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
