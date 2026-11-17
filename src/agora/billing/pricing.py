"""Model pricing port. Prices are USD per token, as exact decimals."""

from decimal import Decimal
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field

from agora.shared.types import NonEmptyStr

UsdPerToken = Annotated[Decimal, Field(ge=0)]


class ModelPrice(BaseModel):
  """Unit prices of one model and where they came from."""

  model_config = ConfigDict(frozen=True)

  input_usd_per_token: UsdPerToken
  output_usd_per_token: UsdPerToken
  source: NonEmptyStr


class PricingProvider(Protocol):
  """Looks up the price of a model; `None` when it is unknown."""

  def price_for(self, model: str) -> ModelPrice | None: ...
