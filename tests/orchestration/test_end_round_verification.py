"""Moderator `end_round` while the debate is paused: the independent
reviewer (the round's fact-check verification) acts at once, the debate
stays paused and `resume` starts the next round, with the topic the
moderator set in between (FakeLLM, the hashing embedder, Qdrant local mode
and SQLite under `tmp_path`)."""

import asyncio
from decimal import Decimal

from agora.debate.models import DebateStatus, RoundStatus
from agora.debate.moderation import parse_topic_change
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import RoundVerificationStatus
from tests.orchestration import test_documentary_debate as documentary
from tests.orchestration.test_documentary_debate import Env
from tests.orchestration.test_round_fact_check import (
  BlockingVerifier,
  fact_check_requests,
  speaker_requests,
)
from tests.orchestration.test_runner import run_until
from tests.orchestration.test_verification_decisions import FlakyVerifier

env = documentary.env

NEW_TOPIC = '¿Cómo reducir el paro juvenil?'
ENDED = 'moderator_ended'
COMPLETED = RoundVerificationStatus.COMPLETED


async def status_of(env: Env) -> tuple[DebateStatus, str | None]:
  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  return debate.status, debate.status_reason


async def round_statuses(env: Env) -> list[RoundStatus]:
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  return [r.status for r in rounds]


async def verification_statuses(
  env: Env,
) -> list[tuple[int, RoundVerificationStatus, str | None]]:
  rounds = await SqliteVerificationRepository(env.conn).list_rounds('d1')
  return [(r.round_number, r.status, r.error) for r in rounds]


async def paused_after_a_turn(env: Env, llm: object) -> DebateRunner:
  """Start a debate that pauses after each intervention (round 1 open)."""
  await env.create(parallel_openings=False, pause_after_each_intervention=True)
  runner = env.runner(llm, env.provider)  # type: ignore[arg-type]
  await runner.start('d1')
  await run_until(env, runner, rounds=3)
  assert await status_of(env) == (DebateStatus.PAUSED, 'auto_pause')
  assert await round_statuses(env) == [RoundStatus.RUNNING]
  return runner


async def started(env: Env, number: int) -> bool:
  for _ in range(1000):
    if any(
      e.payload['round_number'] == number
      for e in env.bus.of_type('round.started')
    ):
      return True
    await asyncio.sleep(0.01)
  return False


async def test_paused_end_round_verifies_the_round_and_stays_paused(
  env: Env,
) -> None:
  llm = documentary.fake_llm()
  runner = await paused_after_a_turn(env, llm)
  assert fact_check_requests(llm) == []

  assert await runner.end_round('d1') is True
  await runner.wait('d1')

  # The reviewer acted: the closed round is verified, and the debate waits.
  assert await status_of(env) == (DebateStatus.PAUSED, ENDED)
  assert await round_statuses(env) == [RoundStatus.COMPLETED]
  assert await verification_statuses(env) == [(1, COMPLETED, None)]
  assert fact_check_requests(llm) != []
  [completed] = env.bus.of_type('round.completed')
  assert completed.payload['reason'] == ENDED
  [verified] = env.bus.of_type('round.verified')
  assert verified.payload['round_number'] == 1
  assert verified.payload['status'] == 'completed'
  assert env.bus.events.index(completed) < env.bus.events.index(verified)
  # No next round, no error event, and a second end_round changes nothing.
  assert [
    e.payload['round_number'] for e in env.bus.of_type('round.started')
  ] == [1]
  assert env.bus.of_type('error') == []
  calls = len(fact_check_requests(llm))
  assert await runner.end_round('d1') is True
  await runner.wait('d1')
  assert len(fact_check_requests(llm)) == calls
  assert len(env.bus.of_type('round.verified')) == 1


async def test_resume_starts_next_round_unverified_again_with_new_topic(
  env: Env,
) -> None:
  llm = documentary.fake_llm()
  runner = await paused_after_a_turn(env, llm)
  await runner.end_round('d1')
  await runner.wait('d1')
  calls = len(fact_check_requests(llm))

  # The moderator sets the next question while the debate is paused.
  await runner.moderate('d1', parse_topic_change({'topic': NEW_TOPIC}))
  assert await status_of(env) == (DebateStatus.PAUSED, ENDED)

  # A restart changes nothing: the persisted rounds are the only state.
  fresh = env.runner(llm, env.provider)
  await fresh.resume('d1')
  assert await started(env, 2)
  await run_until(env, fresh, rounds=3)

  assert len(fact_check_requests(llm)) == calls
  assert len(env.bus.of_type('round.verified')) == 1
  assert [r[:2] for r in await verification_statuses(env)] == [(1, COMPLETED)]
  assert await round_statuses(env) == [
    RoundStatus.COMPLETED,
    RoundStatus.RUNNING,
  ]
  turn = speaker_requests(llm, 2)[0]
  assert NEW_TOPIC in ' '.join(m.content for m in turn.messages)


async def test_failed_verification_awaits_a_decision_and_retry_resumes(
  env: Env,
) -> None:
  llm = FlakyVerifier()
  runner = await paused_after_a_turn(env, llm)

  assert await runner.end_round('d1') is True
  await runner.wait('d1')

  assert await status_of(env) == (
    DebateStatus.AWAITING_VERIFICATION,
    'verification_failed',
  )
  assert await round_statuses(env) == [RoundStatus.COMPLETED]
  [(number, status, _error)] = await verification_statuses(env)
  assert (number, status) == (1, RoundVerificationStatus.FAILED)
  assert not any(
    e.payload['round_number'] == 2 for e in env.bus.of_type('round.started')
  )

  llm.failing = False
  await runner.retry_verification('d1')
  assert await started(env, 2)
  assert [r[:2] for r in await verification_statuses(env)] == [(1, COMPLETED)]
  await runner.stop('d1')


async def test_budget_refusal_awaits_a_decision(env: Env) -> None:
  settings = env.runner_args['settings']
  env.runner_args['settings'] = settings.model_copy(
    update={
      'fact_check_model': 'fake/checker',
      'price_overrides_usd_per_1k_tokens': {
        'fake/checker': (Decimal('1'), Decimal('1'))
      },
    }
  )
  runner = await paused_after_a_turn(env, documentary.fake_llm())

  assert await runner.end_round('d1') is True
  await runner.wait('d1')

  assert await status_of(env) == (
    DebateStatus.AWAITING_VERIFICATION,
    'verification_failed',
  )
  [(_n, status, error)] = await verification_statuses(env)
  assert (status, error) == (RoundVerificationStatus.PAUSED, 'budget')
  assert [e.payload['code'] for e in env.bus.of_type('error')] == [
    'verification_failed'
  ]


async def test_pause_during_the_verification_resumes_it_before_the_next_round(
  env: Env,
) -> None:
  llm = BlockingVerifier()
  runner = await paused_after_a_turn(env, llm)

  assert await runner.end_round('d1') is True
  await asyncio.wait_for(llm.entered.wait(), 30)
  # A second end_round while the reviewer works is a no-op.
  assert await runner.end_round('d1') is True
  assert (await status_of(env))[0] is DebateStatus.RUNNING
  assert await runner.pause('d1') is True

  assert (await status_of(env))[0] is DebateStatus.PAUSED
  assert await verification_statuses(env) == [
    (1, RoundVerificationStatus.PAUSED, 'moderator_pause')
  ]
  assert await round_statuses(env) == [RoundStatus.COMPLETED]
  assert len(env.bus.of_type('round.completed')) == 1
  await runner.stop('d1')
