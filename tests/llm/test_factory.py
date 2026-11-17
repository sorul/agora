from decimal import Decimal

from agora.billing.budget import BudgetGuard
from agora.billing.litellm_pricing import LiteLLMPricing
from agora.billing.metered import MeteredLLMClient
from agora.billing.pricing import ModelPrice
from agora.config import Settings
from agora.llm.factory import build_inner_llm, build_metered_llm, build_pricing
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.litellm_client import LiteLLMClient
from agora.llm.ports import ChatMessage, LLMRequest
from tests.billing.test_metered import MemoryCosts


def settings(**overrides: object) -> Settings:
  return Settings.model_validate({'_env_file': None, **overrides})


def make_request(max_tokens: int | None = 160, **metadata: str) -> LLMRequest:
  return LLMRequest(
    messages=(
      ChatMessage(
        role='system',
        content='Participan @PFN, @UFS y @MFC. Tú hablas por @PFN.',
      ),
      ChatMessage(role='user', content='¿Qué hacemos con la vivienda?'),
    ),
    max_tokens=max_tokens,
    metadata={'agent_acronym': 'PFN', **metadata},
  )


def test_llm_settings_defaults() -> None:
  config = settings()

  assert config.llm_backend == 'fake'
  assert config.default_model == 'fake/debate'
  assert config.llm_timeout_seconds == 60
  assert config.llm_temperature == 0.7
  assert config.fake_stream_delay_seconds == 0


def test_builds_fake_backend_by_default() -> None:
  llm = build_inner_llm(settings())

  assert isinstance(llm, FakeLLM)


def test_builds_litellm_backend() -> None:
  llm = build_inner_llm(
    settings(llm_backend='litellm', default_model='openai/gpt-4o-mini')
  )

  assert isinstance(llm, LiteLLMClient)
  assert llm.default_model == 'openai/gpt-4o-mini'


async def test_fake_backend_answers_in_spanish_with_default_model() -> None:
  llm = build_inner_llm(settings())

  response = await llm.complete(make_request())

  assert response.model == 'fake/debate'
  assert response.content


def test_responder_respects_word_limit_and_varies() -> None:
  responder = SpanishDebateResponder()

  answers = [responder(make_request(max_words='25')) for _ in range(6)]

  assert all(1 <= len(a.split()) <= 25 for a in answers)
  assert len(set(answers)) > 1


def test_responder_derives_limit_from_max_tokens() -> None:
  responder = SpanishDebateResponder(words_to_tokens=Decimal('2'))

  answers = [responder(make_request(max_tokens=40)) for _ in range(5)]

  assert all(len(a.split()) <= 20 for a in answers)


def test_responder_mentions_other_participants_deterministically() -> None:
  first = [SpanishDebateResponder()(make_request()) for _ in range(1)]
  responder = SpanishDebateResponder()
  answers = [responder(make_request()) for _ in range(9)]
  again = SpanishDebateResponder()
  replay = [again(make_request()) for _ in range(9)]

  mentions = [a for a in answers if '@' in a]
  assert answers == replay
  assert first[0] == answers[0]
  assert mentions
  assert all('@PFN' not in a for a in answers)
  assert any('@UFS' in a or '@MFC' in a for a in mentions)


def test_build_pricing_applies_overrides() -> None:
  pricing = build_pricing(
    settings(
      price_overrides_usd_per_1k_tokens={'openai/x': ('1', '2')},
      fake_price_usd_per_1k_tokens='0.5',
    )
  )

  assert isinstance(pricing, LiteLLMPricing)
  assert pricing.price_for('openai/x') == ModelPrice(
    input_usd_per_token=Decimal('0.001'),
    output_usd_per_token=Decimal('0.002'),
    source='settings',
  )
  fake = pricing.price_for('fake/debate')
  assert fake is not None
  assert fake.input_usd_per_token == Decimal('0.0005')


async def test_build_metered_llm_wires_settings() -> None:
  costs = MemoryCosts()
  metered = build_metered_llm(
    settings(fake_price_usd_per_1k_tokens='1'),
    inner=FakeLLM(['uno dos']),
    costs=costs,
    budget=BudgetGuard(Decimal('1')),
  )

  await metered.complete(
    make_request(debate_id='d', agent_id='pfn', purpose='intervention')
  )

  assert isinstance(metered, MeteredLLMClient)
  [record] = costs.records
  assert record.model == 'fake/debate'
  assert record.cost_eur > 0
