"""The debate's model profile drives speakers, budgets and fact-checking."""

from decimal import Decimal

import pytest

from agora.billing.budget import BudgetGuard
from agora.debate.models import DebateConfig, DebateStatus
from agora.llm.catalog import profile_for
from agora.orchestration.runner import DebateBudgetExhaustedError
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from tests.orchestration import test_documentary_debate as documentary
from tests.orchestration import test_runner as runner_tests
from tests.orchestration.test_round_fact_check import fact_check_requests
from tests.orchestration.test_runner import PARTY_IDS, Env, fake_llm

env = runner_tests.env
doc_env = documentary.env

FLASH = 'gemini/gemini-flash-latest'
FREE = (Decimal('0'), Decimal('0'))


def with_free_models(settings: object, **update: object) -> object:
  return settings.model_copy(  # type: ignore[attr-defined]
    update={
      'price_overrides_usd_per_1k_tokens': {
        FLASH: FREE,
        'gemini/gemini-pro-latest': FREE,
      },
      **update,
    }
  )


async def test_debate_model_overrides_spokesperson_and_adds_headroom(
  env: Env,
) -> None:
  env.settings = with_free_models(env.settings)  # type: ignore[assignment]
  personas = SqlitePersonaRepository(env.conn)
  spokesperson = await personas.get_spokesperson_for_party(PARTY_IDS[0])
  assert spokesperson is not None
  await personas.upsert_spokesperson(
    spokesperson.model_copy(update={'model': 'fake/other'})
  )
  await env.create(
    rounds=1,
    max_interventions_per_round=2,
    max_words_per_intervention=200,
    model=FLASH,
  )
  llm = fake_llm()

  runner = env.runner(llm)
  await runner.start('d1')
  await runner.wait('d1')

  assert (await env.debate()).status is DebateStatus.FINISHED
  assert llm.requests
  headroom = profile_for(FLASH).reasoning_headroom_tokens
  for request in llm.requests:
    assert request.model == FLASH
    assert request.reasoning_effort == 'low'
    # Left to `AGORA_LLM_TEMPERATURE` (applied by the client).
    assert request.temperature is None
    # ceil(200 words * 1.6 * 1.25) + the profile's reasoning headroom.
    assert request.max_tokens == 400 + headroom


async def test_historical_config_without_model_runs_with_default(
  env: Env,
) -> None:
  assert DebateConfig.model_validate({'rounds': 1}).model is None
  env.settings = with_free_models(  # type: ignore[assignment]
    env.settings, default_model='gemini/gemini-pro-latest'
  )
  await env.create(
    rounds=1, max_interventions_per_round=2, max_words_per_intervention=30
  )
  llm = fake_llm()

  runner = env.runner(llm)
  await runner.start('d1')
  await runner.wait('d1')

  pro = profile_for('gemini/gemini-pro-latest')
  assert {r.model for r in llm.requests} == {pro.id}
  assert {r.max_tokens for r in llm.requests} == {
    60 + pro.reasoning_headroom_tokens
  }


async def test_fake_debate_keeps_todays_request(env: Env) -> None:
  await env.create(
    parallel_openings=False,
    rounds=1,
    max_interventions_per_round=1,
    max_words_per_intervention=30,
  )
  llm = fake_llm()

  runner = env.runner(llm)
  await runner.start('d1')
  await runner.wait('d1')

  [request] = llm.requests
  assert request.model == 'fake/debate'
  assert request.max_tokens == 60
  assert request.reasoning_effort is None
  assert request.temperature is None


async def test_ensure_budget_uses_the_debate_model_and_headroom(
  env: Env,
) -> None:
  # Output 1 USD per 1k tokens: 200 words cost 400 tokens (0.368 EUR)
  # without the headroom and 400 + 1536 tokens (1.78 EUR) with it.
  env.settings = env.settings.model_copy(
    update={
      'price_overrides_usd_per_1k_tokens': {FLASH: (Decimal('0'), Decimal('1'))}
    }
  )
  flash = await env.create('flash', max_words_per_intervention=200, model=FLASH)
  fake = await env.create('fake', max_words_per_intervention=200)
  runner = env.runner(fake_llm())

  runner._ensure_budget(fake, BudgetGuard(Decimal('1')))
  with pytest.raises(DebateBudgetExhaustedError):
    runner._ensure_budget(flash, BudgetGuard(Decimal('1')))


async def test_fact_check_budgets_and_effort_follow_the_profile(
  doc_env: documentary.Env,
) -> None:
  settings = doc_env.runner_args['settings']
  doc_env.runner_args['settings'] = with_free_models(settings)
  await doc_env.create(model=FLASH)
  llm = documentary.fake_llm()

  await doc_env.run(llm, doc_env.provider)

  flash = profile_for(FLASH)
  checks = fact_check_requests(llm)
  extraction = [
    r for r in checks if r.metadata['purpose'] == 'claim_extraction'
  ]
  verification = [r for r in checks if r.metadata['purpose'] == 'fact_check']
  assert extraction
  assert all(r.model == FLASH for r in checks)
  assert all(r.reasoning_effort == 'low' for r in checks)
  assert all(r.temperature == 0.0 for r in checks)
  assert {r.max_tokens for r in extraction} == {
    flash.fact_check_extraction_tokens
  }
  assert {r.max_tokens for r in verification} <= {
    flash.fact_check_verification_tokens
  }


async def test_explicit_fact_check_model_uses_its_own_profile(
  doc_env: documentary.Env,
) -> None:
  settings = doc_env.runner_args['settings']
  doc_env.runner_args['settings'] = with_free_models(
    settings, fact_check_model='fake/fc'
  )
  await doc_env.create(model=FLASH)
  llm = documentary.fake_llm()

  await doc_env.run(llm, doc_env.provider)

  checks = fact_check_requests(llm)
  assert checks
  assert all(r.model == 'fake/fc' for r in checks)
  assert all(r.reasoning_effort is None for r in checks)
  extraction = [
    r for r in checks if r.metadata['purpose'] == 'claim_extraction'
  ]
  assert {r.max_tokens for r in extraction} == {1500}


async def test_set_budget_keeps_the_debate_model(env: Env) -> None:
  await env.create(max_words_per_intervention=200, model=FLASH)
  runner = env.runner(fake_llm())

  await runner.set_budget('d1', Decimal('5'))

  debate = await env.debate()
  assert debate.config.max_cost_eur == Decimal('5')
  assert debate.config.model == FLASH
