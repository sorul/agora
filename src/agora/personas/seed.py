"""The packaged party catalog and its idempotent seeding.

One catalog ships with the package: the real Spanish parties in
`fixtures/real_parties.json`. The file lists its parties in display
order; that order becomes each party's `catalog_order`. Only catalog
parties are active (offered for new debates and documents). Seeding only
inserts or updates: parties stored earlier that are no longer in the
catalog are never deleted, so historical debates keep loading their
participants.
"""

from collections import Counter
from functools import cache
from importlib.resources import files
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator

from agora.personas.models import Participant
from agora.personas.ports import PersonaRepository

_CATALOG_FILE = 'real_parties.json'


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


def load_personas() -> list[Participant]:
  """Read the party catalog shipped with the package, in catalog order."""
  return list(_catalog())


@cache
def _catalog() -> tuple[Participant, ...]:
  resource = files('agora.personas').joinpath('fixtures', _CATALOG_FILE)
  return tuple(parse_catalog(resource.read_text('utf-8')))


def active_party_ids() -> tuple[str, ...]:
  """Ids of the catalog parties, in catalog order."""
  return tuple(p.party.id for p in _catalog())


async def seed_personas(repository: PersonaRepository) -> int:
  """Upsert every catalog persona; safe to run on every startup.

  Returns the number of personas seeded.
  """
  personas = load_personas()
  for persona in personas:
    await repository.upsert_party(persona.party)
    await repository.upsert_spokesperson(persona.spokesperson)
  return len(personas)
