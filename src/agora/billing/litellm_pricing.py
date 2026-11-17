"""Pricing and token counting backed by litellm's bundled price map."""

from collections.abc import Mapping, Sequence
from decimal import Decimal

from agora.billing.budget import DEFAULT_WORDS_TO_TOKENS, WordTokenCounter
from agora.billing.pricing import ModelPrice
from agora.llm.litellm_support import litellm
from agora.llm.ports import ChatMessage

FAKE_MODEL_PREFIX = 'fake/'


class LiteLLMPricing:
  """Resolves prices: settings overrides, then fake models, then litellm.

  Fake models (ids starting with `fake/`) are priced at a configurable
  flat rate, zero by default, so offline debates still exercise the cost
  layer.
  """

  def __init__(
    self,
    *,
    overrides: Mapping[str, ModelPrice] | None = None,
    fake_price_usd_per_1k_tokens: Decimal = Decimal('0'),
  ) -> None:
    self._overrides = dict(overrides or {})
    per_token = fake_price_usd_per_1k_tokens / 1000
    self._fake_price = ModelPrice(
      input_usd_per_token=per_token,
      output_usd_per_token=per_token,
      source='settings',
    )

  def price_for(self, model: str) -> ModelPrice | None:
    if model in self._overrides:
      return self._overrides[model]
    if model.startswith(FAKE_MODEL_PREFIX):
      return self._fake_price
    try:
      info = litellm.get_model_info(model)
    except Exception:
      return None
    input_cost = info.get('input_cost_per_token')
    output_cost = info.get('output_cost_per_token')
    if input_cost is None or output_cost is None:
      return None
    return ModelPrice(
      input_usd_per_token=Decimal(str(input_cost)),
      output_usd_per_token=Decimal(str(output_cost)),
      source='litellm',
    )


_FALLBACK_COUNTER = WordTokenCounter(DEFAULT_WORDS_TO_TOKENS)


def litellm_token_counter(model: str, messages: Sequence[ChatMessage]) -> int:
  """Count prompt tokens with litellm; fall back to a word estimate."""
  try:
    return int(
      litellm.token_counter(
        model=model,
        messages=[m.model_dump() for m in messages],
      )
    )
  except Exception:
    return _FALLBACK_COUNTER(model, messages)
