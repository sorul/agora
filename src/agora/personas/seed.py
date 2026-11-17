"""Packaged fictional personas and their idempotent seeding."""

from importlib.resources import files

from pydantic import BaseModel, ConfigDict

from agora.personas.models import Participant
from agora.personas.ports import PersonaRepository

_FIXTURE = 'fictional_parties.json'


class _PersonaFixtures(BaseModel):
  model_config = ConfigDict(frozen=True)

  notice: str
  personas: tuple[Participant, ...]


def load_fictional_personas() -> list[Participant]:
  """Read the neutral fictional parties shipped with the package."""
  resource = files('agora.personas').joinpath('fixtures', _FIXTURE)
  fixtures = _PersonaFixtures.model_validate_json(resource.read_text('utf-8'))
  return list(fixtures.personas)


async def seed_fictional_personas(repository: PersonaRepository) -> int:
  """Upsert every fictional persona; safe to run on every startup.

  Returns the number of personas seeded.
  """
  personas = load_fictional_personas()
  for persona in personas:
    await repository.upsert_party(persona.party)
    await repository.upsert_spokesperson(persona.spokesperson)
  return len(personas)
