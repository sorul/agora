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

CallEndReason = Literal[
  'completed',
  'cancelled_web_search_retry',
  'cancelled_word_limit',
  'cancelled_closed_early',
  'cancelled_moderator_pause',
  'cancelled_moderator_stop',
  'cancelled_moderator_message',
  'cancelled_moderator_ended',
  'cancelled_server_shutdown',
  'cancelled',
  'failed_provider',
  'failed_timeout',
  'failed_invalid_output',
  'failed_error',
  'interrupted',
]
"""Why a ledger row's call ended (`CostRecord.end_reason`, migration 30).

- `completed`: the provider answered (`actual` or `estimated` row).
- `cancelled_*`: Agora stopped the call on purpose, an expected outcome
  and never an application error: `web_search_retry` (the speaker
  declared a gap in its documents; the turn is retried with web
  sources), `word_limit` (the turn reached its word limit),
  `closed_early` (the consumer closed the stream without saying why),
  `moderator_pause` / `moderator_stop` / `moderator_ended` (the
  moderator paused, stopped or ended the round), `moderator_message`
  (the turn was superseded by a moderator message),
  `server_shutdown`, or `cancelled` (the task was cancelled for no
  recorded reason).
- `failed_*`: the call did not produce an answer: `provider` (provider
  error), `timeout`, `invalid_output` (the stream ended without a
  completed response) or `error` (any other exception).
- `interrupted`: the server crashed while the call was open (startup
  recovery).

`None` while the call is pending and for rows stored before migration
30. A call refused by the budget never reaches the provider and writes
no row (it raises `BudgetExceededError`, logged as `llm.call.refused`).
"""

CallOutcome = Literal['pending', 'completed', 'cancelled', 'failed', 'unknown']


def call_outcome(
  status: AccountingStatus, end_reason: CallEndReason | None
) -> CallOutcome:
  """The coarse outcome of a ledger row: `cancelled` calls are expected
  (never errors); `unknown` is an `incomplete` row stored before the end
  reason existed."""
  if end_reason is None:
    if status == 'pending':
      return 'pending'
    return 'unknown' if status == 'incomplete' else 'completed'
  if end_reason == 'completed':
    return 'completed'
  if end_reason.startswith('cancelled'):
    return 'cancelled'
  return 'failed'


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
  written before migration 19). `end_reason` says why the call ended
  (see `CallEndReason`; `outcome` is its coarse class). `estimated` is the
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
  end_reason: CallEndReason | None = None

  @property
  def outcome(self) -> CallOutcome:
    return call_outcome(self.accounting_status, self.end_reason)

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
