"""Composition helpers: the only place that builds LLM clients.

Orchestration must receive the `MeteredLLMClient` from
`build_metered_llm`, never the inner client directly.
"""

from decimal import Decimal

from agora.billing.budget import BudgetGuard
from agora.billing.litellm_pricing import LiteLLMPricing, litellm_token_counter
from agora.billing.metered import CostObserver, MeteredLLMClient
from agora.billing.ports import CostRepository
from agora.billing.pricing import ModelPrice
from agora.config import Settings
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMClient

__all__ = [
  'build_inner_llm',
  'build_metered_llm',
  'build_pricing',
]


def build_inner_llm(settings: Settings) -> LLMClient:
  """Return the provider client selected by `settings.llm_backend`."""
  if settings.llm_backend == 'litellm':
    from agora.llm.litellm_client import LiteLLMClient

    return LiteLLMClient(
      default_model=settings.default_model,
      timeout_seconds=settings.llm_timeout_seconds,
      temperature=settings.llm_temperature,
    )
  return FakeLLM(
    responder=SpanishDebateResponder(
      words_to_tokens=settings.words_to_tokens_factor
    ),
    model=settings.default_model,
    chunk_delay_seconds=settings.fake_stream_delay_seconds,
  )


def build_pricing(settings: Settings) -> LiteLLMPricing:
  thousand = Decimal('1000')
  overrides = {
    model: ModelPrice(
      input_usd_per_token=input_price / thousand,
      output_usd_per_token=output_price / thousand,
      source='settings',
    )
    for model, (input_price, output_price) in (
      settings.price_overrides_usd_per_1k_tokens.items()
    )
  }
  return LiteLLMPricing(
    overrides=overrides,
    fake_price_usd_per_1k_tokens=settings.fake_price_usd_per_1k_tokens,
  )


def build_metered_llm(
  settings: Settings,
  *,
  inner: LLMClient,
  costs: CostRepository,
  budget: BudgetGuard,
  observer: CostObserver | None = None,
) -> MeteredLLMClient:
  """Wrap `inner` with pricing, the debate's budget and cost recording."""
  return MeteredLLMClient(
    inner,
    pricing=build_pricing(settings),
    costs=costs,
    budget=budget,
    default_model=settings.default_model,
    fx_usd_to_eur=settings.usd_to_eur_rate,
    token_counter=litellm_token_counter,
    observer=observer,
  )
