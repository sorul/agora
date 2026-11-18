"""Packaged persona catalogs and their idempotent seeding.

Two catalogs ship with the package: `real` (Spanish parties, the
production default) and `fictional` (neutral test data). A catalog file
lists its parties in display order; that order becomes each party's
`catalog_order`. Seeding only inserts or updates: parties of other
catalogs already in the database are never deleted, so historical
debates keep loading their participants.
"""

from collections import Counter
from importlib.resources import files
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator

from agora.personas.models import Participant, PersonaCatalog
from agora.personas.ports import PersonaRepository

_FIXTURES: dict[PersonaCatalog, str] = {
  'real': 'real_parties.json',
  'fictional': 'fictional_parties.json',
}


class _PersonaFixtures(BaseModel):
  model_config = ConfigDict(frozen=True)

  notice: str
  personas: tuple[Participant, ...]

  @model_validator(mode='after')
  def _check(self) -> Self:
    parties = [p.party for p in self.personas]
    for label, values in (
      ('party ids', [p.id for p in parties]),
      ('party handles', [p.acronym for p in parties]),
      ('spokesperson ids', [p.spokesperson.id for p in self.personas]),
    ):
      repeated = sorted(v for v, n in Counter(values).items() if n > 1)
      if repeated:
        raise ValueError(f'{label} must be unique: {", ".join(repeated)}')
    for persona in self.personas:
      if persona.party.color is None:
        raise ValueError(f'party {persona.party.id} needs a color')
      if persona.spokesperson.party_id != persona.party.id:
        raise ValueError(
          f'spokesperson {persona.spokesperson.id} must belong to party '
          f'{persona.party.id}'
        )
    return self


def parse_catalog(text: str) -> list[Participant]:
  """Validate a catalog document and number its parties in order.

  Raises `pydantic.ValidationError` on duplicate party ids, handles or
  spokesperson ids, a missing color or a mismatched spokesperson.
  """
  fixtures = _PersonaFixtures.model_validate_json(text)
  return [
    persona.model_copy(
      update={'party': persona.party.model_copy(update={'catalog_order': i})}
    )
    for i, persona in enumerate(fixtures.personas)
  ]


def load_personas(catalog: PersonaCatalog) -> list[Participant]:
  """Read one of the catalogs shipped with the package."""
  resource = files('agora.personas').joinpath('fixtures', _FIXTURES[catalog])
  return parse_catalog(resource.read_text('utf-8'))


def load_real_personas() -> list[Participant]:
  """The real Spanish parties with their simulated spokespeople."""
  return load_personas('real')


def load_fictional_personas() -> list[Participant]:
  """The neutral fictional parties used as test data."""
  return load_personas('fictional')


async def seed_personas(
  repository: PersonaRepository, catalog: PersonaCatalog
) -> int:
  """Upsert every persona of `catalog`; safe to run on every startup.

  Returns the number of personas seeded.
  """
  personas = load_personas(catalog)
  for persona in personas:
    await repository.upsert_party(persona.party)
    await repository.upsert_spokesperson(persona.spokesperson)
  return len(personas)


async def seed_fictional_personas(repository: PersonaRepository) -> int:
  """Upsert the fictional catalog (test data)."""
  return await seed_personas(repository, 'fictional')
