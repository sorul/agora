"""Ports of the billing feature, implemented by outbound adapters."""

from decimal import Decimal
from typing import Protocol

from agora.billing.models import CostRecord


class CostRepository(Protocol):
  """Append-only ledger of LLM call costs (EUR)."""

  async def add(self, record: CostRecord) -> None: ...

  async def list_for_debate(self, debate_id: str) -> list[CostRecord]: ...

  async def total_for_debate(self, debate_id: str) -> Decimal: ...

  async def totals_by_agent(self, debate_id: str) -> dict[str, Decimal]: ...
