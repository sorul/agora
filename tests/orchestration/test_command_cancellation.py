"""Moderator commands survive their caller (FakeLLM, SQLite under
`tmp_path`).

Once a command's pending record is committed it is settled even when the
caller (the socket's receive task) is cancelled, an effect raises, or
the debate disappears; a duplicate id always gets the settled answer,
the same one startup recovery would give."""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from agora.debate.commands import (
  CommandRecord,
  CommandType,
  ModeratorCommand,
)
from agora.debate.models import DebateStatus
from agora.orchestration.commands import ModeratorCommandService
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.moderator_command_repository import (
  SqliteModeratorCommandRepository,
)
from tests.orchestration import test_runner
from tests.orchestration.test_command_durability import (
  INTERRUPTED,
  restart,
  seed_pending,
  service_for,
  set_status,
  stored,
)
from tests.orchestration.test_pause_resume import (
  start_and_pause_mid_stream,
  status_of,
)
from tests.orchestration.test_runner import Env, fake_llm

env = test_runner.env


class Gate:
  """Holds a runner call after its effect, so a test can cancel the
  caller of `handle` before the command settles."""

  def __init__(self) -> None:
    self.entered = asyncio.Event()
    self.release = asyncio.Event()
    self.calls = 0

  def wrap(
    self, original: Callable[..., Awaitable[Any]]
  ) -> Callable[..., Awaitable[Any]]:
    async def gated(*args: Any, **kwargs: Any) -> Any:
      self.calls += 1
      result = await original(*args, **kwargs)
      self.entered.set()
      await self.release.wait()
      return result

    return gated


async def settled(env: Env, command_id: str) -> CommandRecord:
  for _ in range(500):
    record = await stored(env, command_id)
    if record is not None:
      return record
    await asyncio.sleep(0.01)
  raise AssertionError(f'{command_id} never settled')


async def pending_ids(env: Env) -> list[str]:
  repository = SqliteModeratorCommandRepository(env.conn)
  return [p.command_id for p in await repository.pending_commands()]


async def cancel_while_gated(
  commands: ModeratorCommandService, gate: Gate, command: ModeratorCommand
) -> None:
  caller = asyncio.create_task(commands.handle('d1', command))
  await asyncio.wait_for(gate.entered.wait(), 10)
  caller.cancel()
  with contextlib.suppress(asyncio.CancelledError):
    await caller


async def test_a_disconnect_during_stop_still_settles_the_stop(
  env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
  await env.create(rounds=1)
  await set_status(env, DebateStatus.PAUSED)
  runner = env.runner(fake_llm())
  gate = Gate()
  monkeypatch.setattr(runner, 'stop', gate.wrap(runner.stop))
  commands = service_for(env, runner)
  stop = ModeratorCommand(type='stop', command_id='s1')

  await cancel_while_gated(commands, gate, stop)
  gate.release.set()

  record = await settled(env, 's1')
  assert (record.status, record.code) == ('accepted', None)
  assert await pending_ids(env) == []
  assert (await status_of(env))[0] is DebateStatus.STOPPED
  statuses = len(env.bus.of_type('debate.status'))

  # The client reconnects and resends the same id: replayed, not applied.
  assert await commands.handle('d1', stop) == record
  assert gate.calls == 1
  assert len(env.bus.of_type('debate.status')) == statuses
  assert await restart(env) == []


@pytest.mark.parametrize('type', ['start', 'resume'])
async def test_a_disconnect_while_awaiting_the_launch_still_settles_it(
  env: Env, monkeypatch: pytest.MonkeyPatch, type: CommandType
) -> None:
  await env.create(rounds=1, max_interventions_per_round=4)
  runner = env.runner(fake_llm(delay=0.005))
  if type == 'resume':
    await start_and_pause_mid_stream(env, runner)
  gate = Gate()
  monkeypatch.setattr(
    runner, 'wait_status_change', gate.wrap(runner.wait_status_change)
  )
  commands = service_for(env, runner)
  command = ModeratorCommand(type=type, command_id='c1')

  await cancel_while_gated(commands, gate, command)
  gate.release.set()

  record = await settled(env, 'c1')
  assert (record.status, record.code) == ('accepted', None)
  assert await commands.handle('d1', command) == record
  assert gate.calls == 1
  await runner.stop('d1')


async def test_a_duplicate_of_an_in_flight_command_replays_its_outcome(
  env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
  await env.create(rounds=1)
  await set_status(env, DebateStatus.PAUSED)
  runner = env.runner(fake_llm())
  gate = Gate()
  monkeypatch.setattr(runner, 'stop', gate.wrap(runner.stop))
  commands = service_for(env, runner)
  stop = ModeratorCommand(type='stop', command_id='s1')

  await cancel_while_gated(commands, gate, stop)
  # Resent while the first is still pending: it waits for that outcome.
  duplicate = asyncio.create_task(commands.handle('d1', stop))
  await asyncio.sleep(0.05)
  assert not duplicate.done()
  gate.release.set()

  replay = await asyncio.wait_for(duplicate, 10)
  assert replay == await settled(env, 's1')
  assert replay.status == 'accepted'
  assert gate.calls == 1


@pytest.mark.parametrize(
  ('after_effect', 'expected'),
  [(True, ('accepted', None)), (False, ('rejected', INTERRUPTED))],
)
async def test_an_effect_that_raises_settles_its_pending_record(
  env: Env,
  monkeypatch: pytest.MonkeyPatch,
  after_effect: bool,
  expected: tuple[str, str | None],
) -> None:
  await env.create(rounds=1)
  await set_status(env, DebateStatus.PAUSED)
  runner = env.runner(fake_llm())
  original = runner.stop
  calls = 0

  async def broken(*args: Any, **kwargs: Any) -> bool:
    nonlocal calls
    calls += 1
    if after_effect:
      await original(*args, **kwargs)
    raise RuntimeError('boom')

  monkeypatch.setattr(runner, 'stop', broken)
  commands = service_for(env, runner)
  stop = ModeratorCommand(type='stop', command_id='s1')

  with pytest.raises(RuntimeError, match='boom'):
    await commands.handle('d1', stop)

  record = await stored(env, 's1')
  assert record is not None
  assert (record.status, record.code) == expected
  assert await pending_ids(env) == []
  assert await commands.handle('d1', stop) == record
  assert calls == 1


@pytest.mark.parametrize(
  ('left', 'expected'),
  [
    (DebateStatus.STOPPED, ('accepted', None)),
    (DebateStatus.PAUSED, ('rejected', INTERRUPTED)),
  ],
)
async def test_a_leftover_pending_command_settles_like_recovery(
  env: Env, left: DebateStatus, expected: tuple[str, str | None]
) -> None:
  await env.create(rounds=1)
  await set_status(env, left)
  await seed_pending(env, 's1', 'stop', DebateStatus.PAUSED)
  runner = env.runner(fake_llm())
  stop = ModeratorCommand(type='stop', command_id='s1')

  record = await service_for(env, runner).handle('d1', stop)

  assert (record.status, record.code) == expected
  assert await stored(env, 's1') == record
  # Never applied again, and recovery has nothing left to answer.
  assert (await status_of(env))[0] is left
  assert await restart(env) == []
  assert await service_for(env, runner).handle('d1', stop) == record


async def test_a_debate_deleted_before_settling_is_not_acknowledged(
  env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
  await env.create(rounds=1)
  await set_status(env, DebateStatus.PAUSED)
  runner = env.runner(fake_llm())
  original = runner.stop

  async def stop_and_delete(*args: Any, **kwargs: Any) -> bool:
    stopped = await original(*args, **kwargs)
    await env.conn.execute("DELETE FROM debates WHERE id = 'd1'")
    await env.conn.commit()
    return stopped

  monkeypatch.setattr(runner, 'stop', stop_and_delete)
  stop = ModeratorCommand(type='stop', command_id='s1')

  record = await service_for(env, runner).handle('d1', stop)

  assert (record.status, record.code) == ('rejected', 'debate_not_found')


async def test_shutdown_settles_commands_still_in_flight(
  env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
  await env.create(rounds=1)
  await set_status(env, DebateStatus.PAUSED)
  runner: DebateRunner = env.runner(fake_llm())
  gate = Gate()
  monkeypatch.setattr(runner, 'stop', gate.wrap(runner.stop))
  commands = service_for(env, runner)

  await cancel_while_gated(
    commands, gate, ModeratorCommand(type='stop', command_id='s1')
  )
  await asyncio.wait_for(commands.shutdown(timeout=0.05), 10)

  record = await stored(env, 's1')
  assert record is not None
  assert (record.status, record.code) == ('accepted', None)
  assert await pending_ids(env) == []
