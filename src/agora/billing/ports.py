"""Ports of the billing feature, implemented by outbound adapters."""

from decimal import Decimal
from typing import Protocol

from agora.billing.models import AccountingStatus, CostRecord


class CostRepository(Protocol):
  """Ledger of LLM call costs (EUR), one row per call (`call_id`).

  Totals include every accounting status: pending and incomplete rows are
  conservative estimates of money that may have been spent.
  """

  async def add(self, record: CostRecord) -> None:
    """Insert a new row."""
    ...

  async def save(self, record: CostRecord) -> None:
    """Insert the row, or replace the row with the same `call_id`."""
    ...

  async def list_for_debate(self, debate_id: str) -> list[CostRecord]: ...

  async def total_for_debate(self, debate_id: str) -> Decimal: ...

  async def totals_by_agent(self, debate_id: str) -> dict[str, Decimal]: ...

  async def totals_by_status(
    self, debate_id: str
  ) -> dict[AccountingStatus, Decimal]:
    """Totals per status; a status appears once it has at least one row."""
    ...
