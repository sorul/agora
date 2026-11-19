from decimal import Decimal

from agora.config import Settings
from agora.llm.catalog import (
  CURATED_PROFILES,
  FAKE_PROFILE,
  available_profiles,
  default_profile,
  find_available,
  intervention_max_tokens,
  profile_for,
)

GEMINI_IDS = [
  'gemini/gemini-flash-lite-latest',
  'gemini/gemini-flash-latest',
  'gemini/gemini-pro-latest',
]


def settings(**overrides: object) -> Settings:
  return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


def test_fake_backend_offers_only_the_fake_profile_with_todays_limits() -> None:
  profiles = available_profiles(settings())

  assert profiles == (FAKE_PROFILE,)
  fake = profiles[0]
  assert fake.id == 'fake/debate'
  assert (fake.min_words, fake.max_words, fake.default_words) == (20, 2000, 300)
  assert fake.reasoning_effort is None
  assert fake.reasoning_headroom_tokens == 0
  assert fake.fact_check_extraction_tokens == 1500
  assert fake.fact_check_verification_tokens == 2000
  assert default_profile(settings()) == FAKE_PROFILE


def test_litellm_backend_offers_the_curated_gemini_profiles() -> None:
  config = settings(
    llm_backend='litellm', default_model='gemini/gemini-flash-latest'
  )

  profiles = available_profiles(config)

  assert [p.id for p in profiles] == GEMINI_IDS
  assert all(p.reasoning_effort == 'low' for p in profiles)
  assert all(p.min_words <= p.default_words <= p.max_words for p in profiles)
  assert all(p.reasoning_headroom_tokens > 0 for p in profiles)
  for profile in profiles:
    assert profile.fact_check_extraction_tokens > 1500
    assert profile.fact_check_verification_tokens > 2000
  assert default_profile(config).id == 'gemini/gemini-flash-latest'
  assert default_profile(config).label == 'Gemini Flash (recomendado)'


def test_an_unlisted_default_model_is_synthesized_first() -> None:
  config = settings(llm_backend='litellm', default_model='openai/gpt-4o-mini')

  profiles = available_profiles(config)

  assert [p.id for p in profiles] == ['openai/gpt-4o-mini', *GEMINI_IDS]
  synthesized = profiles[0]
  assert synthesized == default_profile(config)
  assert (synthesized.min_words, synthesized.max_words) == (20, 2000)
  assert synthesized.default_words == 300
  assert synthesized.reasoning_effort is None
  assert synthesized.reasoning_headroom_tokens == 0
  assert synthesized.fact_check_extraction_tokens == 1500
  assert synthesized.fact_check_verification_tokens == 2000


def test_fake_backend_with_another_default_keeps_working() -> None:
  config = settings(default_model='modelo-inexistente-xyz')

  assert [p.id for p in available_profiles(config)] == [
    'modelo-inexistente-xyz',
    'fake/debate',
  ]


def test_find_available_only_returns_offered_models() -> None:
  fake = settings()

  assert find_available(fake, 'fake/debate') == FAKE_PROFILE
  assert find_available(fake, 'gemini/gemini-flash-latest') is None
  assert find_available(fake, 'otro/modelo') is None


def test_profile_for_falls_back_to_a_synthesized_profile() -> None:
  assert profile_for('gemini/gemini-pro-latest').reasoning_effort == 'low'
  unknown = profile_for('fake/fc')
  assert unknown.id == 'fake/fc'
  assert unknown.reasoning_headroom_tokens == 0


def test_intervention_tokens_add_the_reasoning_headroom() -> None:
  flash = profile_for('gemini/gemini-flash-latest')
  factor = Decimal('1.6') * Decimal('1.25')

  assert intervention_max_tokens(FAKE_PROFILE, 30, factor) == 60
  assert intervention_max_tokens(flash, 200, factor) == (
    400 + flash.reasoning_headroom_tokens
  )


def test_fake_backend_with_a_curated_default_uses_the_curated_profile() -> None:
  config = settings(default_model='gemini/gemini-flash-latest')

  profiles = available_profiles(config)

  assert [p.id for p in profiles] == [
    'gemini/gemini-flash-latest',
    'fake/debate',
  ]
  assert profiles[0] == profile_for('gemini/gemini-flash-latest')
  assert default_profile(config) == profile_for(config.default_model)


def test_curated_profiles_leave_the_temperature_to_the_settings() -> None:
  # `None`: the client applies `AGORA_LLM_TEMPERATURE`.
  assert all(p.temperature is None for p in CURATED_PROFILES)
