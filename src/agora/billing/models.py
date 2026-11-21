"""Billing domain models. Money is always `Decimal`, in euros."""

from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agora.shared.types import NonEmptyStr, UtcDatetime, utc_now

NonNegativeInt = Annotated[int, Field(ge=0)]

AccountingStatus = Literal['pending', 'actual', 'estimated', 'incomplete']
"""How a ledger row's cost was established.

- `pending`: written before the provider call; holds the worst case.
- `actual`: the provider reported usage.
- `estimated`: the call finished without usage; holds the worst case.
- `incomplete`: the call was cancelled, failed, timed out, was closed
  early or the server crashed; holds a conservative estimate.
"""

ESTIMATED_STATUSES: frozenset[AccountingStatus] = frozenset(
  {'pending', 'estimated', 'incomplete'}
)


class TokenUsage(BaseModel):
  """Tokens consumed by a single LLM call."""

  model_config = ConfigDict(frozen=True)

  prompt_tokens: NonNegativeInt
  completion_tokens: NonNegativeInt

  @property
  def total_tokens(self) -> int:
    return self.prompt_tokens + self.completion_tokens


class CostRecord(BaseModel):
  """Cost attributed to one agent call within a debate round.

  Each LLM call owns one row, identified by `call_id` and updated in place
  as the call progresses (see `AccountingStatus`). `latency_ms` is the
  wall time of the provider call (`None` while pending and for rows
  written before migration 19). `estimated` is the
  legacy flag, always `accounting_status != 'actual'`; when only
  `estimated` is given, the status is derived from it. `pricing_source`
  names where the unit price came from (for example `litellm`).
  """

  model_config = ConfigDict(frozen=True)

  debate_id: NonEmptyStr
  agent_id: NonEmptyStr
  round_number: NonNegativeInt
  model: NonEmptyStr
  usage: TokenUsage
  cost_eur: Annotated[Decimal, Field(ge=0)]
  purpose: NonEmptyStr
  pricing_source: NonEmptyStr
  intervention_id: str | None = None
  call_id: NonEmptyStr = Field(default_factory=lambda: uuid4().hex)
  accounting_status: AccountingStatus = 'actual'
  estimated: bool = False
  latency_ms: NonNegativeInt | None = None
  created_at: UtcDatetime = Field(default_factory=utc_now)

  @model_validator(mode='before')
  @classmethod
  def _sync_estimated(cls, data: Any) -> Any:
    if not isinstance(data, dict):
      return data
    status = data.get('accounting_status')
    if status is None:
      status = 'estimated' if data.get('estimated') else 'actual'
    return {
      **data,
      'accounting_status': status,
      'estimated': status != 'actual',
    }


class CostBreakdown(BaseModel):
  """Confirmed versus estimated spend of a debate.

  `estimated_eur` covers `estimated`, `incomplete` and `pending` rows;
  `has_incomplete` is true when any call was interrupted or never closed.
  """

  model_config = ConfigDict(frozen=True)

  actual_eur: Decimal
  estimated_eur: Decimal
  has_incomplete: bool

  @classmethod
  def of(cls, by_status: dict[AccountingStatus, Decimal]) -> 'CostBreakdown':
    zero = Decimal('0')
    return cls(
      actual_eur=by_status.get('actual', zero),
      estimated_eur=sum(
        (v for k, v in by_status.items() if k in ESTIMATED_STATUSES), zero
      ),
      has_incomplete=any(k in ('incomplete', 'pending') for k in by_status),
    )


class UsageStats(BaseModel):
  """LLM usage of one agent and purpose within a debate.

  Aggregates every ledger row (pending and incomplete rows included, as
  in the cost totals). `incomplete_calls` counts `incomplete` and
  `pending` rows; `avg_latency_ms` ignores rows without a latency and is
  `None` when none has one. `system_agent` marks Agora's own agents
  (fact-checker, coordinator, summarizer) as opposed to participants.
  """

  model_config = ConfigDict(frozen=True)

  agent_id: str
  purpose: str
  system_agent: bool
  calls: NonNegativeInt
  incomplete_calls: NonNegativeInt
  prompt_tokens: NonNegativeInt
  completion_tokens: NonNegativeInt
  cost_eur: Decimal
  avg_latency_ms: float | None = None


def format_eur(value: Decimal) -> str:
  """Plain decimal string for an amount: no exponent, no trailing zeros."""
  if not value:
    return '0'
  return format(value.normalize(), 'f')
