"""Automatic pause after each party intervention (FakeLLM): the debate
pauses with reason `auto_pause` before the next speaker, resumes where it
stopped and never re-pauses before its own first turn."""

from typing import Any

from agora.debate.models import (
  DebateConfig,
  DebateStatus,
  Intervention,
  InterventionKind,
)
from agora.debate.moderation import parse_moderator_message
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.runner import AUTO_PAUSE_REASON, DebateRunner
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from tests.orchestration import test_runner
from tests.orchestration.test_pause_resume import (
  _noop,
  recover,
  status_of,
)
from tests.orchestration.test_runner import Env, fake_llm, run_until

env = test_runner.env

AUTO = AUTO_PAUSE_REASON


async def create(env: Env, **config: Any) -> None:
  await env.create(
    **{
      'rounds': 1,
      'max_interventions_per_round': 4,
      'fact_check_enabled': False,
      'parallel_openings': False,
      'pause_after_each_intervention': True,
      **config,
    }
  )


async def stored(env: Env) -> list[Intervention]:
  return [
    i
    for i in await SqliteDebateRepository(env.conn).list_interventions('d1')
    if i.kind is not InterventionKind.MODERATOR
  ]


async def settle(env: Env, runner: DebateRunner) -> None:
  await run_until(env, runner, 'd1', rounds=3)


def test_the_model_default_is_off_and_the_flag_round_trips() -> None:
  assert DebateConfig().pause_after_each_intervention is False
  config = DebateConfig(pause_after_each_intervention=True)
  assert DebateConfig.model_validate_json(
    config.model_dump_json()
  ).pause_after_each_intervention


async def test_pauses_after_the_first_intervention_and_keeps_it(
  env: Env,
) -> None:
  await create(env)
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await settle(env, runner)

  assert await status_of(env) == (DebateStatus.PAUSED, AUTO)
  assert len(await stored(env)) == 1
  [status] = [
    e.payload
    for e in env.bus.of_type('debate.status')
    if e.payload['status'] == 'paused'
  ]
  assert status['reason'] == AUTO
  assert 'Reanudar' in status['message']
  assert env.bus.of_type('error') == []
  assert env.bus.of_type('intervention.cancelled') == []


async def test_resume_continues_and_pauses_after_each_next_turn(
  env: Env,
) -> None:
  await create(env)
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await settle(env, runner)
  first = await stored(env)

  await runner.resume('d1')
  await settle(env, runner)

  second = await stored(env)
  assert await status_of(env) == (DebateStatus.PAUSED, AUTO)
  # Exactly one new turn per resume: no pause loop, nothing repeated.
  assert len(second) == 2
  assert second[:1] == first
  assert second[1].speaker_id != first[0].speaker_id


async def test_every_resume_runs_the_debate_to_the_end(env: Env) -> None:
  await create(env)
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await settle(env, runner)
  for _ in range(40):
    status, _reason = await status_of(env)
    if status is DebateStatus.STOPPED:
      break
    assert status is DebateStatus.PAUSED
    await runner.resume('d1')
    await settle(env, runner)
  assert (await status_of(env))[0] is DebateStatus.STOPPED
  # The debate never finishes by itself: it went on into round 2 until
  # the helper stopped it; round 1 ended naturally after four turns.
  stored_turns = await stored(env)
  first_round = [i for i in stored_turns if i.round_number == 1]
  assert len(first_round) == 4
  assert [i.sequence for i in stored_turns] == list(
    range(1, len(stored_turns) + 1)
  )


async def test_the_flag_off_runs_to_completion(env: Env) -> None:
  await create(env, pause_after_each_intervention=False)
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await settle(env, runner)

  assert (await status_of(env))[0] is DebateStatus.STOPPED
  rows = await stored(env)
  assert len([i for i in rows if i.round_number == 1]) == 4


async def test_parallel_openings_pause_once_after_the_batch(env: Env) -> None:
  await create(env, parallel_openings=True)
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await settle(env, runner)

  rows = await stored(env)
  openings = [i for i in rows if i.kind is InterventionKind.OPENING]
  assert await status_of(env) == (DebateStatus.PAUSED, AUTO)
  assert len(openings) == len(test_runner.PARTY_IDS) == len(rows)
  paused = [
    e
    for e in env.bus.of_type('debate.status')
    if e.payload['status'] == 'paused'
  ]
  assert len(paused) == 1


async def test_a_moderator_message_while_auto_paused_is_kept(
  env: Env,
) -> None:
  await create(env)
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await settle(env, runner)

  await runner.moderate('d1', parse_moderator_message({'text': 'Sea breve.'}))

  assert await status_of(env) == (DebateStatus.PAUSED, AUTO)
  await runner.resume('d1')
  await settle(env, runner)
  assert await status_of(env) == (DebateStatus.PAUSED, AUTO)
  assert len(await stored(env)) == 2


async def test_resume_after_a_restart_continues_from_the_auto_pause(
  env: Env,
) -> None:
  await create(env)
  first = env.runner(fake_llm())
  await first.start('d1')
  await settle(env, first)
  before = await stored(env)
  first._settle = _noop  # type: ignore[method-assign]

  await recover(env)
  assert await status_of(env) == (DebateStatus.PAUSED, AUTO)
  async with open_checkpointer(env.settings.checkpoints_path) as saver:
    second = DebateRunner(
      settings=env.settings,
      inner_llm=fake_llm(),
      sink=env.bus,
      checkpointer=saver,
    )
    assert not second.is_running('d1')
    await second.resume('d1')
    await settle(env, second)

  after = await stored(env)
  assert after[: len(before)] == before
  assert len(after) == len(before) + 1
  assert await status_of(env) == (DebateStatus.PAUSED, AUTO)
