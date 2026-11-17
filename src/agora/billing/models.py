"""Billing domain models. Money is always `Decimal`, in euros."""

from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from agora.shared.types import NonEmptyStr, UtcDatetime, utc_now

NonNegativeInt = Annotated[int, Field(ge=0)]


class TokenUsage(BaseModel):
  """Tokens consumed by a single LLM call."""

  model_config = ConfigDict(frozen=True)

  prompt_tokens: NonNegativeInt
  completion_tokens: NonNegativeInt

  @property
  def total_tokens(self) -> int:
    return self.prompt_tokens + self.completion_tokens


class CostRecord(BaseModel):
  """Cost attributed to one agent call within a debate round."""

  model_config = ConfigDict(frozen=True)

  debate_id: NonEmptyStr
  agent_id: NonEmptyStr
  round_number: NonNegativeInt
  model: NonEmptyStr
  usage: TokenUsage
  cost_eur: Annotated[Decimal, Field(ge=0)]
  created_at: UtcDatetime = Field(default_factory=utc_now)
