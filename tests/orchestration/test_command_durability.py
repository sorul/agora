"""Durable, atomic moderator commands (FakeLLM, SQLite under `tmp_path`).

Pure-SQLite effects (moderator message, topic change, budget change)
commit with their command record; task effects (start, stop, pause,
resume, verification decisions, the cut of a mid-turn message) record a
`pending` command first, and startup recovery settles what a crash left
pending."""

import asyncio
from decimal import Decimal
from typing import Any

import pytest

from agora.debate.commands import CommandRecord, ModeratorCommand
from agora.debate.models import DebateStatus
from agora.orchestration.commands import (
  REJECTION_MESSAGES,
  ModeratorCommandService,
)
from agora.orchestration.recovery import (
  reconcile_interrupted_debates,
  settle_pending_commands,
)
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.budget_repository import SqliteBudgetRepository
from agora.persistence.sqlite.database import open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.moderator_command_repository import (
  SqliteModeratorCommandRepository,
)
from agora.persistence.sqlite.recovery_repository import (
  SqliteRecoveryRepository,
)
from tests.orchestration import test_runner
from tests.orchestration.test_pause_resume import (
  start_and_pause_mid_stream,
  status_of,
  until,
)
from tests.orchestration.test_runner import Env, fake_llm

env = test_runner.env

INTERRUPTED = 'command_interrupted'


def service_for(env: Env, runner: DebateRunner) -> ModeratorCommandService:
  return ModeratorCommandService(
    runner=runner,
    connect=lambda: open_database(env.settings.database_path),
  )


def message(command_id: str = 'm1') -> ModeratorCommand:
  return ModeratorCommand(
    type='moderator_message',
    command_id=command_id,
    payload={'text': '¿Y la vivienda?'},
  )


def budget(command_id: str = 'b1', amount: float = 0.9) -> ModeratorCommand:
  return ModeratorCommand(
    type='set_budget', command_id=command_id, payload={'max_cost_eur': amount}
  )


async def moderator_rows(env: Env, debate_id: str = 'd1') -> list[str]:
  rows = await SqliteDebateRepository(env.conn).list_interventions(debate_id)
  return [i.content for i in rows if not i.is_party_turn]


async def stored(env: Env, command_id: str) -> CommandRecord | None:
  return await SqliteModeratorCommandRepository(env.conn).get('d1', command_id)


async def restart(env: Env) -> list[CommandRecord]:
  """What a fresh process does at startup: debates first, then the
  commands a crash left pending."""
  store = SqliteRecoveryRepository(env.conn)
  await reconcile_interrupted_debates(store, env.saver, env.bus)
  return await settle_pending_commands(store)


def fail_record_writes(monkeypatch: pytest.MonkeyPatch) -> None:
  """Every settled-record write raises (the pending insert still works)."""

  async def boom(*args: Any, **kwargs: Any) -> None:
    raise RuntimeError('disk full')

  for name in ('add', 'save'):
    monkeypatch.setattr(
      SqliteModeratorCommandRepository, name, boom, raising=False
    )


async def set_status(
  env: Env, status: DebateStatus, debate_id: str = 'd1'
) -> None:
  await env.conn.execute(
    'UPDATE debates SET status = ?, status_reason = NULL WHERE id = ?',
    (status.value, debate_id),
  )
  await env.conn.commit()


async def seed_pending(
  env: Env, command_id: str, type: str, observed: DebateStatus
) -> None:
  await env.conn.execute(
    'INSERT INTO moderator_commands (debate_id, command_id, type, payload,'
    ' status, observed_status, created_at, settled_at)'
    " VALUES ('d1', ?, ?, '{}', 'pending', ?, ?, ?)",
    (
      command_id,
      type,
      observed.value,
      '2026-11-18T10:00:00+00:00',
      '2026-11-18T10:00:00+00:00',
    ),
  )
  await env.conn.commit()


# Pure-SQLite effects: the record commits with the effect, or neither.


async def test_a_failed_record_write_rolls_back_the_message(
  env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
  await env.create(rounds=1, max_interventions_per_round=4)
  runner = env.runner(fake_llm(delay=0.005))
  await start_and_pause_mid_stream(env, runner)
  commands = service_for(env, runner)
  fail_record_writes(monkeypatch)
  published = len(env.bus.of_type('intervention.completed'))

  with pytest.raises(RuntimeError, match='disk full'):
    await commands.handle('d1', message())

  assert await moderator_rows(env) == []
  assert len(env.bus.of_type('intervention.completed')) == published
  monkeypatch.undo()
  assert await stored(env, 'm1') is None


async def test_a_failed_record_write_rolls_back_the_budget_change(
  env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
  await env.create(rounds=1, max_cost_eur=Decimal('0.5'))
  commands = service_for(env, env.runner(fake_llm()))
  fail_record_writes(monkeypatch)

  with pytest.raises(RuntimeError, match='disk full'):
    await commands.handle('d1', budget())

  assert (await env.debate()).config.max_cost_eur == Decimal('0.5')
  changes = await SqliteBudgetRepository(env.conn).list_changes('d1')
  assert changes == []
  assert env.bus.of_type('budget.updated') == []


async def test_a_failed_record_write_restores_the_live_limit(
  env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
  await env.create(rounds=1, max_cost_eur=Decimal('0.5'))
  runner = env.runner(fake_llm(delay=0.005))
  commands = service_for(env, runner)
  await runner.start('d1')
  fail_record_writes(monkeypatch)

  with pytest.raises(RuntimeError, match='disk full'):
    await commands.handle('d1', budget(amount=0.9))

  run = runner._runs['d1']
  assert run.context is not None and run.context.budget is not None
  assert run.context.budget.max_cost_eur == Decimal('0.5')
  await runner.stop('d1')


async def test_a_duplicate_message_after_a_restart_replays_the_record(
  env: Env,
) -> None:
  await env.create(rounds=1, max_interventions_per_round=4)
  runner = env.runner(fake_llm(delay=0.005))
  await start_and_pause_mid_stream(env, runner)
  first = await service_for(env, runner).handle('d1', message())
  first_budget = await service_for(env, runner).handle('d1', budget())

  assert await restart(env) == []
  again = service_for(env, env.runner(fake_llm()))
  replay = await again.handle('d1', message())
  replay_budget = await again.handle('d1', budget())

  assert first.status == 'accepted'
  assert replay == first == await stored(env, 'm1')
  assert replay_budget == first_budget
  assert await moderator_rows(env) == ['¿Y la vivienda?']
  changes = await SqliteBudgetRepository(env.conn).list_changes('d1')
  assert [c.command_id for c in changes] == ['b1']


# Task effects: pending first, settled after the effect.


async def test_a_crash_before_settling_a_pause_is_settled_by_recovery(
  env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
  await env.create(rounds=1, max_interventions_per_round=4)
  runner = env.runner(fake_llm(delay=0.005))
  async with env.bus.subscribe('d1') as subscription:
    await runner.start('d1')
    await until(subscription, lambda e: e.type == 'intervention.token')
  fail_record_writes(monkeypatch)
  pause = ModeratorCommand(type='pause', command_id='p1')

  with pytest.raises(RuntimeError, match='disk full'):
    await service_for(env, runner).handle('d1', pause)
  monkeypatch.undo()

  # The effect is durable, the record still pending: no ack was sent.
  assert (await status_of(env))[0] is DebateStatus.PAUSED
  assert await stored(env, 'p1') is None
  [settled] = await restart(env)
  assert settled.command_id == 'p1'
  assert settled.status == 'accepted'
  assert await stored(env, 'p1') == settled
  statuses = len(env.bus.of_type('debate.status'))

  replay = await service_for(env, env.runner(fake_llm())).handle('d1', pause)

  assert replay == settled
  assert len(env.bus.of_type('debate.status')) == statuses
  assert (await status_of(env))[0] is DebateStatus.PAUSED


async def test_a_crash_before_settling_a_stop_is_settled_by_recovery(
  env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
  await env.create(rounds=1)
  await set_status(env, DebateStatus.PAUSED)
  fail_record_writes(monkeypatch)
  stop = ModeratorCommand(type='stop', command_id='s1')

  with pytest.raises(RuntimeError, match='disk full'):
    await service_for(env, env.runner(fake_llm())).handle('d1', stop)
  monkeypatch.undo()

  assert (await status_of(env))[0] is DebateStatus.STOPPED
  [settled] = await restart(env)
  assert settled.status == 'accepted'
  replay = await service_for(env, env.runner(fake_llm())).handle('d1', stop)
  assert replay == settled


@pytest.mark.parametrize(
  ('type', 'observed', 'left', 'accepted'),
  [
    ('start', DebateStatus.CREATED, DebateStatus.RUNNING, True),
    ('start', DebateStatus.CREATED, DebateStatus.CREATED, False),
    ('resume', DebateStatus.PAUSED, DebateStatus.RUNNING, True),
    ('resume', DebateStatus.INTERRUPTED, DebateStatus.INTERRUPTED, False),
    ('resume', DebateStatus.RUNNING, DebateStatus.RUNNING, False),
    (
      'retry_verification',
      DebateStatus.AWAITING_VERIFICATION,
      DebateStatus.FINISHED,
      True,
    ),
    (
      'skip_verification',
      DebateStatus.AWAITING_VERIFICATION,
      DebateStatus.AWAITING_VERIFICATION,
      False,
    ),
    ('pause', DebateStatus.RUNNING, DebateStatus.PAUSING, True),
    ('pause', DebateStatus.RUNNING, DebateStatus.RUNNING, False),
    ('pause', DebateStatus.CREATED, DebateStatus.CREATED, False),
    ('stop', DebateStatus.RUNNING, DebateStatus.STOPPED, True),
    ('stop', DebateStatus.RUNNING, DebateStatus.RUNNING, False),
    ('stop', DebateStatus.STOPPED, DebateStatus.STOPPED, False),
    ('moderator_message', DebateStatus.RUNNING, DebateStatus.RUNNING, False),
  ],
)
async def test_recovery_settles_pending_commands_from_the_debate_state(
  env: Env,
  type: str,
  observed: DebateStatus,
  left: DebateStatus,
  accepted: bool,
) -> None:
  await env.create(rounds=1)
  await set_status(env, left)
  await seed_pending(env, 'c1', type, observed)

  [settled] = await restart(env)

  assert settled == await stored(env, 'c1')
  if accepted:
    assert (settled.status, settled.code) == ('accepted', None)
  else:
    assert (settled.status, settled.code) == ('rejected', INTERRUPTED)
    assert settled.message == REJECTION_MESSAGES[INTERRUPTED]


async def test_recovery_is_idempotent_and_never_resumes(env: Env) -> None:
  await env.create(rounds=1)
  await env.create('d2', rounds=1)
  await set_status(env, DebateStatus.PAUSED)
  await seed_pending(env, 'c1', 'resume', DebateStatus.PAUSED)
  await seed_pending(env, 'c2', 'stop', DebateStatus.PAUSED)

  first = await restart(env)
  second = await restart(env)

  assert sorted((r.command_id, r.status) for r in first) == [
    ('c1', 'rejected'),
    ('c2', 'rejected'),
  ]
  assert second == []
  assert await stored(env, 'c1') == next(
    r for r in first if r.command_id == 'c1'
  )
  assert (await status_of(env))[0] is DebateStatus.PAUSED
  assert (await env.debate('d2')).status is DebateStatus.CREATED


# Serialization and isolation.


async def test_concurrent_duplicate_budget_changes_apply_once(
  env: Env,
) -> None:
  await env.create(rounds=1, max_cost_eur=Decimal('0.5'))
  commands = service_for(env, env.runner(fake_llm()))

  first, second = await asyncio.gather(
    commands.handle('d1', budget()), commands.handle('d1', budget())
  )

  assert first == second
  assert first.status == 'accepted'
  changes = await SqliteBudgetRepository(env.conn).list_changes('d1')
  assert len(changes) == 1


async def test_commands_on_other_debates_proceed_independently(
  env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
  await env.create(rounds=1)
  await env.create('d2', rounds=1)
  runner = env.runner(fake_llm())
  commands = service_for(env, runner)
  release = asyncio.Event()
  entered = asyncio.Event()
  original = runner.set_budget

  async def gated(debate_id: str, *args: Any, **kwargs: Any) -> Any:
    if debate_id == 'd1':
      entered.set()
      await release.wait()
    return await original(debate_id, *args, **kwargs)

  monkeypatch.setattr(runner, 'set_budget', gated)
  blocked = asyncio.create_task(commands.handle('d1', budget()))
  await asyncio.wait_for(entered.wait(), 5)

  other = await asyncio.wait_for(commands.handle('d2', budget()), 5)

  assert other.status == 'accepted'
  assert not blocked.done()
  release.set()
  assert (await blocked).status == 'accepted'


async def test_a_message_that_cuts_a_turn_settles_its_pending_record(
  env: Env,
) -> None:
  await env.create(rounds=1, max_interventions_per_round=4)
  runner = env.runner(fake_llm(delay=0.005))
  async with env.bus.subscribe('d1') as subscription:
    await runner.start('d1')
    await until(subscription, lambda e: e.type == 'intervention.token')
  commands = SqliteModeratorCommandRepository(env.conn)

  outcome = await service_for(env, runner).handle('d1', message())

  assert outcome.status == 'accepted'
  assert outcome == await stored(env, 'm1')
  assert await commands.pending_commands() == []
  assert env.bus.of_type('intervention.cancelled') != []
  await runner.wait('d1')
  assert await moderator_rows(env) == ['¿Y la vivienda?']
