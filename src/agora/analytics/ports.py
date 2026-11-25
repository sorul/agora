"""Read port of the analytics service (implemented by
`agora.persistence.sqlite.analytics_repository`)."""

from typing import Protocol

from agora.analytics.models import RoundSpan, TraceCounters
from agora.billing.models import CostRecord
from agora.knowledge.models import RetrievalLogEntry


class AnalyticsReader(Protocol):
  async def debate_status(self, debate_id: str) -> str | None:
    """The debate's status, or `None` when it does not exist."""
    ...

  async def cost_records(self, debate_id: str | None) -> list[CostRecord]:
    """Ledger rows of one debate, or of every debate with `None`."""
    ...

  async def round_spans(self, debate_id: str | None) -> list[RoundSpan]:
    """Status and round span of one debate, or of every debate."""
    ...

  async def retrieval_logs(self, debate_id: str) -> list[RetrievalLogEntry]: ...

  async def trace_counters(self, debate_id: str) -> TraceCounters: ...

  async def repetition_kinds(self, debate_id: str) -> dict[str, int]:
    """Repetition flags per kind."""
    ...

  async def summary_statuses(self, debate_id: str) -> dict[str, int]:
    """Memory summary attempts per status (`valid`, `rejected`)."""
    ...

  async def intervention_count(self, debate_id: str) -> int: ...
