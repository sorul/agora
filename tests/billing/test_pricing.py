from decimal import Decimal
from typing import Any

import pytest

from agora.billing import litellm_pricing
from agora.billing.litellm_pricing import LiteLLMPricing, litellm_token_counter
from agora.billing.pricing import ModelPrice, PricingProvider
from agora.llm.litellm_support import litellm
from agora.llm.ports import ChatMessage

MESSAGES = (
  ChatMessage(role='system', content='Eres un portavoz ficticio'),
  ChatMessage(role='user', content='Hola a todos'),
)


def test_satisfies_port() -> None:
  provider: PricingProvider = LiteLLMPricing()

  assert provider is not None


def test_reads_litellm_price_map_as_exact_decimals(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  def fake_info(model: str) -> dict[str, Any]:
    assert model == 'openai/some-model'
    return {'input_cost_per_token': 1.5e-07, 'output_cost_per_token': 6e-07}

  monkeypatch.setattr(litellm, 'get_model_info', fake_info)

  price = LiteLLMPricing().price_for('openai/some-model')

  assert price == ModelPrice(
    input_usd_per_token=Decimal('1.5e-07'),
    output_usd_per_token=Decimal('6e-07'),
    source='litellm',
  )


def test_bundled_price_map_knows_a_common_model() -> None:
  price = LiteLLMPricing().price_for('gpt-4o-mini')

  assert price is not None
  assert price.output_usd_per_token > 0


def test_unknown_model_has_no_price() -> None:
  assert LiteLLMPricing().price_for('nobody/unknown-model-xyz') is None


def test_incomplete_price_entry_is_unavailable(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(
    litellm, 'get_model_info', lambda model: {'input_cost_per_token': None}
  )

  assert LiteLLMPricing().price_for('openai/x') is None


def test_overrides_win_over_price_map() -> None:
  override = ModelPrice(
    input_usd_per_token=Decimal('0.001'),
    output_usd_per_token=Decimal('0.002'),
    source='settings',
  )
  pricing = LiteLLMPricing(overrides={'gpt-4o-mini': override})

  assert pricing.price_for('gpt-4o-mini') == override


def test_fake_models_use_configured_rate() -> None:
  pricing = LiteLLMPricing(fake_price_usd_per_1k_tokens=Decimal('0.5'))

  price = pricing.price_for('fake/debate')

  assert price == ModelPrice(
    input_usd_per_token=Decimal('0.0005'),
    output_usd_per_token=Decimal('0.0005'),
    source='settings',
  )
  assert LiteLLMPricing().price_for('fake/x') == ModelPrice(
    input_usd_per_token=Decimal('0'),
    output_usd_per_token=Decimal('0'),
    source='settings',
  )


def test_litellm_token_counter_counts_messages() -> None:
  assert litellm_token_counter('gpt-4o-mini', MESSAGES) > 0


def test_litellm_token_counter_falls_back_to_words(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  def boom(**kwargs: object) -> int:
    raise RuntimeError('tokenizer unavailable')

  monkeypatch.setattr(litellm, 'token_counter', boom)

  # 7 words * 1.6 = 11.2 -> 12 tokens
  assert litellm_pricing.litellm_token_counter('x', MESSAGES) == 12
