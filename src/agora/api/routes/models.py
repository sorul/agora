"""The curated models a new debate may choose."""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends

from agora.api.dependencies import get_app_settings
from agora.api.schemas import ModelOut
from agora.billing.models import format_eur
from agora.config import Settings
from agora.llm.catalog import available_profiles
from agora.llm.factory import build_pricing

router = APIRouter(prefix='/api/models', tags=['models'])

_THOUSAND = Decimal('1000')


@router.get('')
async def list_models(
  settings: Annotated[Settings, Depends(get_app_settings)],
) -> list[ModelOut]:
  """Offered models in order; `default` marks `AGORA_DEFAULT_MODEL`."""
  pricing = build_pricing(settings)
  rate = settings.usd_to_eur_rate * _THOUSAND
  models: list[ModelOut] = []
  for profile in available_profiles(settings):
    price = pricing.price_for(profile.id)
    models.append(
      ModelOut(
        id=profile.id,
        label=profile.label,
        reasoning=profile.reasoning,
        min_words=profile.min_words,
        max_words=profile.max_words,
        default_words=profile.default_words,
        price_in_eur_per_1k=(
          None
          if price is None
          else format_eur(price.input_usd_per_token * rate)
        ),
        price_out_eur_per_1k=(
          None
          if price is None
          else format_eur(price.output_usd_per_token * rate)
        ),
        default=profile.id == settings.default_model,
      )
    )
  return models
