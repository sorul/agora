"""Ports of the personas feature, implemented by outbound adapters."""

from collections.abc import Sequence
from typing import Protocol

from agora.personas.models import Participant, Party, Spokesperson


class PersonaRepository(Protocol):
  """Catalog of parties and their single spokesperson each."""

  async def upsert_party(self, party: Party) -> None:
    """Insert or update by id; `PartyConflictError` on acronym clash."""
    ...

  async def upsert_spokesperson(self, spokesperson: Spokesperson) -> None:
    """Insert or update by id.

    Raises `PartyNotFoundError` for an unknown party and
    `SpokespersonConflictError` when the party already has another one.
    """
    ...

  async def list_parties(
    self, *, is_fictional: bool | None = None
  ) -> list[Party]:
    """Parties in catalog order, optionally by the legacy fictional flag."""
    ...

  async def get_party(self, party_id: str) -> Party | None: ...

  async def get_spokesperson_for_party(
    self, party_id: str
  ) -> Spokesperson | None: ...

  async def list_participants_for(
    self, party_ids: Sequence[str]
  ) -> list[Participant]:
    """Return exactly the selected parties, in the given order.

    Raises `PartyNotFoundError` naming the first party that is unknown or
    has no spokesperson.
    """
    ...
