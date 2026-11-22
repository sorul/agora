"""Moderator `end_round`: the moderator closes the current round (the
question) on demand. The round ends as an `EndRound` with reason
`moderator_ended`, its verification runs and the next round starts
(FakeLLM, SQLite under `tmp_path`)."""

import asyncio

from agora.debate.commands import ModeratorCommand
from agora.debate.models import DebateStatus, RoundStatus
from agora.orchestration.commands import ModeratorCommandService
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from tests.orchestration import test_runner
from tests.orchestration.test_command_durability import service_for, stored
from tests.orchestration.test_pause_resume import (
  start_and_pause_mid_stream,
  status_of,
  until,
)
from tests.orchestration.test_runner import Env, fake_llm

env = test_runner.env

ENDED = 'moderator_ended'


async def round_statuses(env: Env) -> list[RoundStatus]:
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  return [r.status for r in rounds]


async def start_streaming(env: Env, runner: DebateRunner) -> None:
  async with env.bus.subscribe('d1') as subscription:
    await runner.start('d1')
    await until(subscription, lambda e: e.type == 'intervention.token')


async def wait_for_round(env: Env, number: int) -> None:
  for _ in range(1000):
    started = env.bus.of_type('round.started')
    if any(e.payload['round_number'] == number for e in started):
      return
    await asyncio.sleep(0.01)
  raise AssertionError(f'round {number} never started')


async def test_end_round_while_streaming_cuts_the_turn_and_starts_the_next(
  env: Env,
) -> None:
  await env.create(parallel_openings=False, max_words_per_intervention=30)
  runner = env.runner(fake_llm(delay=0.01))
  await start_streaming(env, runner)

  assert await runner.end_round('d1') is True
  await wait_for_round(env, 2)

  completed = env.bus.of_type('round.completed')
  assert (
    completed[0].payload['round_number'],
    completed[0].payload['reason'],
  ) == (1, ENDED)
  assert completed[0].payload['status'] == 'completed'
  [cancelled] = env.bus.of_type('intervention.cancelled')
  assert cancelled.payload == {'reason': ENDED}
  stored_rows = await SqliteDebateRepository(env.conn).list_interventions('d1')
  assert cancelled.intervention_id not in {i.id for i in stored_rows}
  assert (await status_of(env))[0] is DebateStatus.RUNNING
  assert (await round_statuses(env))[0] is RoundStatus.COMPLETED
  # The forced end is verified like a natural one, before round 2.
  types = [e.type for e in env.bus.events]
  verified = next(
    i
    for i, e in enumerate(env.bus.events)
    if e.type == 'round.verified' and e.payload['round_number'] == 1
  )
  assert types.index('round.completed') < verified
  assert verified < next(
    i
    for i, e in enumerate(env.bus.events)
    if e.type == 'round.started' and e.payload['round_number'] == 2
  )
  await runner.stop('d1')


async def test_end_round_while_paused_closes_it_and_resume_starts_the_next(
  env: Env,
) -> None:
  await env.create(parallel_openings=False, max_words_per_intervention=30)
  runner = env.runner(fake_llm(delay=0.01))
  await start_and_pause_mid_stream(env, runner)
  assert await round_statuses(env) == [RoundStatus.RUNNING]

  assert await runner.end_round('d1') is True
  await runner.wait('d1')

  # Applied at once, without resuming the debate: the round is verified
  # right away and the debate stays paused (see test_end_round_verification).
  assert await status_of(env) == (DebateStatus.PAUSED, ENDED)
  assert await round_statuses(env) == [RoundStatus.COMPLETED]
  [completed] = env.bus.of_type('round.completed')
  assert completed.payload == {
    'round_number': 1,
    'status': 'completed',
    'reason': ENDED,
  }
  # Idempotent: the round is already closed.
  assert await runner.end_round('d1') is True
  assert len(env.bus.of_type('round.completed')) == 1
  [verified] = env.bus.of_type('round.verified')
  assert verified.payload['round_number'] == 1
  assert verified.payload['status'] == 'not_applicable'

  await runner.resume('d1')
  await wait_for_round(env, 2)
  assert len(env.bus.of_type('round.verified')) == 1
  assert (await round_statuses(env))[:2] == [
    RoundStatus.COMPLETED,
    RoundStatus.RUNNING,
  ]
  await runner.stop('d1')


async def test_end_round_is_refused_without_a_live_or_paused_debate(
  env: Env,
) -> None:
  await env.create()
  runner = env.runner(fake_llm())

  assert await runner.end_round('d1') is False  # still `created`


async def test_service_accepts_end_round_once_and_replays_the_duplicate(
  env: Env,
) -> None:
  await env.create(parallel_openings=False, max_words_per_intervention=30)
  runner = env.runner(fake_llm(delay=0.01))
  commands = service_for(env, runner)
  await start_streaming(env, runner)
  command = ModeratorCommand(type='end_round', command_id='e1')

  record = await commands.handle('d1', command)
  assert (record.status, record.code) == ('accepted', None)
  await wait_for_round(env, 2)
  assert await commands.handle('d1', command) == record
  assert await stored(env, 'e1') == record
  assert len(env.bus.of_type('round.completed')) == 1
  await runner.stop('d1')


async def test_service_rejects_end_round_when_nothing_runs(env: Env) -> None:
  await env.create()
  commands: ModeratorCommandService = service_for(env, env.runner(fake_llm()))

  record = await commands.handle(
    'd1', ModeratorCommand(type='end_round', command_id='e1')
  )

  assert (record.status, record.code) == ('rejected', 'not_running')


async def test_rounds_keep_starting_until_the_moderator_stops(
  env: Env,
) -> None:
  # No round limit: the debate only ends with `stop` (or its budget).
  await env.create(parallel_openings=False, max_words_per_intervention=30)
  runner = env.runner(fake_llm())

  await runner.start('d1')
  await wait_for_round(env, 4)

  assert (await status_of(env))[0] is DebateStatus.RUNNING
  assert (await round_statuses(env))[:3] == [RoundStatus.COMPLETED] * 3
  assert await runner.stop('d1') is True
  assert (await status_of(env))[0] is DebateStatus.STOPPED
