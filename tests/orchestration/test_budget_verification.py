"""Budget changes and round verifications: a verification refused by the
budget waits for the moderator, who raises the limit and retries it
(FakeLLM, the hashing embedder, Qdrant local mode, SQLite)."""

import asyncio
from decimal import Decimal

from agora.debate.commands import ModeratorCommand
from agora.debate.models import DebateStatus
from agora.orchestration.commands import ModeratorCommandService
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import RoundVerificationStatus
from tests.orchestration import test_documentary_debate as documentary
from tests.orchestration import test_runner
from tests.orchestration.test_documentary_debate import Env
from tests.orchestration.test_pause_resume import GatedBus
from tests.orchestration.test_round_fact_check import (
  fact_check_requests,
  speaker_requests,
)
from tests.orchestration.test_runner import run_until

env = documentary.env
pytestmark = test_runner.NO_THREAD_ERRORS

PAUSED = RoundVerificationStatus.PAUSED
COMPLETED = RoundVerificationStatus.COMPLETED


def service_for(env: Env, runner: DebateRunner) -> ModeratorCommandService:
  settings = env.runner_args['settings']
  env.track(runner)
  return ModeratorCommandService(
    runner=runner, connect=lambda: open_database(settings.database_path)
  )


def command(type: str, command_id: str, **payload: object) -> ModeratorCommand:
  return ModeratorCommand.model_validate(
    {
      'type': type,
      'command_id': command_id,
      'payload': payload,
      'expected_status': 'awaiting_verification',
    }
  )


async def status_of(env: Env) -> tuple[DebateStatus, str | None]:
  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  return debate.status, debate.status_reason


async def claim_keys(env: Env) -> list[tuple[str, str]]:
  claims = await SqliteVerificationRepository(env.conn).list_claims('d1')
  return [(c.claim.intervention_id, c.claim.quote) for c in claims]


async def test_raise_budget_then_retry_verifies_without_regenerating(
  env: Env,
) -> None:
  settings = env.runner_args['settings']
  env.runner_args['settings'] = settings.model_copy(
    update={
      'fact_check_model': 'fake/checker',
      'price_overrides_usd_per_1k_tokens': {
        'fake/checker': (Decimal('1'), Decimal('1'))
      },
    }
  )
  await env.create()
  llm = documentary.fake_llm()
  runner = env.runner(llm, env.provider)
  service = service_for(env, runner)
  await runner.start('d1')
  await run_until(env, runner, rounds=1)
  assert await status_of(env) == (
    DebateStatus.AWAITING_VERIFICATION,
    'verification_failed',
  )
  [refused] = await SqliteVerificationRepository(env.conn).list_rounds('d1')
  assert (refused.status, refused.error) == (PAUSED, 'budget')
  before = await SqliteDebateRepository(env.conn).list_interventions('d1')
  turns = len(speaker_requests(llm, 1))

  raised = await service.handle(
    'd1', command('set_budget', 'b-1', max_cost_eur=50)
  )
  assert raised.status == 'accepted'
  # Raising the limit never retries by itself.
  await asyncio.sleep(0.05)
  assert (await status_of(env))[0] is DebateStatus.AWAITING_VERIFICATION
  assert fact_check_requests(llm) == []
  retried = await service.handle('d1', command('retry_verification', 'v-1'))
  await run_until(env, runner, rounds=1)
  replay = await service.handle('d1', command('retry_verification', 'v-1'))

  assert retried.status == 'accepted'
  assert replay == retried
  assert (await status_of(env))[0] is DebateStatus.STOPPED
  [verification] = await SqliteVerificationRepository(env.conn).list_rounds(
    'd1'
  )
  assert verification.status is COMPLETED
  assert verification.attempt == 2
  assert (
    await SqliteDebateRepository(env.conn).list_interventions('d1') == before
  )
  assert len(speaker_requests(llm, 1)) == turns
  keys = await claim_keys(env)
  assert keys
  assert len(keys) == len(set(keys))
  attempts = await SqliteVerificationRepository(env.conn).list_attempts('d1')
  assert [(a.attempt, a.status, a.error) for a in attempts] == [
    (1, PAUSED, 'budget'),
    (2, COMPLETED, None),
  ]


async def test_a_lowered_live_limit_refuses_the_verifier(env: Env) -> None:
  settings = env.runner_args['settings']
  env.runner_args['settings'] = settings.model_copy(
    update={'fake_price_usd_per_1k_tokens': Decimal('0.01')}
  )
  await env.create()
  bus = GatedBus('round.completed')
  env.runner_args['sink'] = bus
  env.bus = bus
  llm = documentary.fake_llm()
  runner = env.runner(llm, env.provider)
  await runner.start('d1')
  await asyncio.wait_for(bus.reached.wait(), 30)
  # Round 1 ended, its verification has not started: lower the live
  # limit to exactly what is committed.
  committed = await SqliteCostRepository(env.conn).total_for_debate('d1')
  await runner.set_budget('d1', committed)
  bus.release.set()
  await run_until(env, runner, rounds=2)

  assert await status_of(env) == (
    DebateStatus.AWAITING_VERIFICATION,
    'verification_failed',
  )
  [verification] = await SqliteVerificationRepository(env.conn).list_rounds(
    'd1'
  )
  assert (verification.status, verification.error) == (PAUSED, 'budget')
  assert fact_check_requests(llm) == []
  assert speaker_requests(llm, 2) == []
  error = bus.of_type('error')[-1].payload
  assert (error['round_number'], error['error']) == (1, 'budget')

  await runner.set_budget('d1', Decimal('50'))
  await runner.retry_verification('d1')
  await run_until(env, runner, rounds=2)

  assert (await status_of(env))[0] is DebateStatus.STOPPED
  rounds = await SqliteVerificationRepository(env.conn).list_rounds('d1')
  assert [r.status for r in rounds] == [COMPLETED, COMPLETED]
