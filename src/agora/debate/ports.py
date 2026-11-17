"""Ports of the debate feature, implemented by outbound adapters."""

from typing import Protocol

from agora.debate.models import Debate, DebateStatus, Intervention


class DebateRepository(Protocol):
  """Persistence of debates and their ordered interventions."""

  async def add(self, debate: Debate) -> None: ...

  async def get(self, debate_id: str) -> Debate | None: ...

  async def update_status(
    self, debate_id: str, status: DebateStatus
  ) -> None: ...

  async def append_intervention(self, intervention: Intervention) -> None: ...

  async def list_interventions(
    self,
    debate_id: str,
    *,
    after_sequence: int | None = None,
    limit: int | None = None,
  ) -> list[Intervention]: ...
