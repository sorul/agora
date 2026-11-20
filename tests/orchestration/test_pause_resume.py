"""Moderator pause / resume of a debate task (FakeLLM, SQLite under
`tmp_path`): pausing cancels the active generation, resuming continues
mid-round from the persisted transcript."""

import asyncio
from collections import Counter
from decimal import Decimal
from typing import Any

import pytest

from agora.billing.models import CostRecord, TokenUsage
from agora.debate.commands import ModeratorCommand
from agora.debate.models import (
  DebateStatus,
  Intervention,
  RoundStatus,
)
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.commands import ModeratorCommandService
from agora.orchestration.coordinator.state import per_agent_cap
from agora.orchestration.event_bus import Subscription
from agora.orchestration.events import DebateEvent, EventType
from agora.orchestration.recovery import reconcile_interrupted_debates
from agora.orchestration.runner import (
  DebateAlreadyRunningError,
  DebateBudgetExhaustedError,
  DebateNotResumableError,
  DebateRunner,
)
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.recovery_repository import (
  SqliteRecoveryRepository,
)
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from tests.orchestration import test_runner
from tests.orchestration.test_runner import Env, RecordingBus, fake_llm

env = test_runner.env

PAUSE = 'moderator_pause'


class GatedBus(RecordingBus):
  """Holds the task after publishing the `nth` event of `type`."""

  def __init__(self, type: EventType, nth: int = 1) -> None:
    super().__init__()
    self.gate_type = type
    self.nth = nth
    self.reached = asyncio.Event()
    self.release = asyncio.Event()
    self._seen = 0

  async def publish(
    self,
    type: EventType,
    debate_id: str,
    payload: dict[str, Any],
    *,
    intervention_id: str | None = None,
  ) -> DebateEvent:
    event = await super().publish(
      type, debate_id, payload, intervention_id=intervention_id
    )
    if type == self.gate_type:
      self._seen += 1
      if self._seen == self.nth:
        self.reached.set()
        await self.release.wait()
    return event


async def until(
  subscription: Subscription, predicate: Any, *, timeout: float = 30
) -> DebateEvent:
  async def wait() -> DebateEvent:
    async for event in subscription:
      if predicate(event):
        return event
    raise AssertionError('subscription ended')

  return await asyncio.wait_for(wait(), timeout)


async def start_and_pause_mid_stream(
  env: Env, runner: DebateRunner, *, completed: int = 1
) -> None:
  """Start the debate and pause it while it streams the intervention
  after `completed` finished ones."""
  done = 0

  def streaming(event: DebateEvent) -> bool:
    nonlocal done
    done += event.type == 'intervention.completed'
    return done >= completed and event.type == 'intervention.token'

  async with env.bus.subscribe('d1') as subscription:
    await runner.start('d1')
    await until(subscription, streaming)
  assert await runner.pause('d1') is True


async def interventions(env: Env) -> list[Intervention]:
  return await SqliteDebateRepository(env.conn).list_interventions('d1')


async def status_of(env: Env) -> tuple[DebateStatus, str | None]:
  debate = await env.debate()
  return debate.status, debate.status_reason


def turn_requests(llm: Any) -> list[Any]:
  """The intervention requests (hybrid coordinator calls excluded)."""
  return [r for r in llm.requests if r.metadata['purpose'] == 'intervention']


def statuses(env: Env) -> list[str]:
  return [e.payload['status'] for e in env.bus.of_type('debate.status')]


def assert_turns_valid(
  stored: list[Intervention], *, max_per_round: int, parties: int
) -> None:
  assert [i.sequence for i in stored] == list(range(1, len(stored) + 1))
  assert len({i.id for i in stored}) == len(stored)
  for number in {i.round_number for i in stored}:
    in_round = [i for i in stored if i.round_number == number]
    assert len(in_round) <= max_per_round
    counts = Counter(i.speaker_id for i in in_round)
    assert max(counts.values()) <= per_agent_cap(max_per_round, parties)


async def test_pause_mid_stream_discards_the_partial_and_keeps_the_round(
  env: Env,
) -> None:
  await env.create(
    parallel_openings=False, rounds=1, max_interventions_per_round=4
  )
  runner = env.runner(fake_llm(delay=0.005))

  await start_and_pause_mid_stream(env, runner)

  assert not runner.is_running('d1')
  assert await status_of(env) == (DebateStatus.PAUSED, PAUSE)
  [cancelled] = env.bus.of_type('intervention.cancelled')
  assert cancelled.payload == {'reason': PAUSE}
  stored = await interventions(env)
  assert len(stored) == 1
  assert cancelled.intervention_id not in {i.id for i in stored}
  # The open round stays open, so the debate resumes inside it.
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [(r.number, r.status) for r in rounds] == [(1, RoundStatus.RUNNING)]
  assert env.bus.of_type('round.completed') == []
  # The cut call is settled (never left pending), so its cost counts.
  costs = await SqliteCostRepository(env.conn).list_for_debate('d1')
  [cut] = [c for c in costs if c.intervention_id == cancelled.intervention_id]
  assert cut.accounting_status == 'incomplete'
  assert all(c.accounting_status != 'pending' for c in costs)
  assert statuses(env)[-2:] == ['pausing', 'paused']
  # A moderator pause is not an error.
  assert all(e.payload['code'] != PAUSE for e in env.bus.of_type('error'))


async def test_resume_continues_the_round_without_repeating_turns(
  env: Env,
) -> None:
  await env.create(rounds=2, max_interventions_per_round=4)
  llm = fake_llm(delay=0.005)
  runner = env.runner(llm)
  await start_and_pause_mid_stream(env, runner, completed=2)
  before = await interventions(env)
  requests = len(turn_requests(llm))

  await runner.resume('d1')
  await runner.wait('d1')

  assert (await status_of(env))[0] is DebateStatus.FINISHED
  after = await interventions(env)
  assert after[: len(before)] == before
  assert_turns_valid(after, max_per_round=4, parties=len(env_parties()))
  # The resumed turn does not repeat the last speaker of the round.
  assert after[len(before)].speaker_id != before[-1].speaker_id
  # Only the cut turn and later ones were requested again.
  assert len(turn_requests(llm)) - requests == len(after) - len(before)
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [(r.number, r.status) for r in rounds] == [
    (1, RoundStatus.COMPLETED),
    (2, RoundStatus.COMPLETED),
  ]
  started = [e.payload for e in env.bus.of_type('round.started')]
  assert started == [
    {'round_number': 1},
    {'round_number': 1, 'resumed': True},
    {'round_number': 2},
  ]
  assert statuses(env) == [
    'running',
    'pausing',
    'paused',
    'running',
    'finished',
  ]


def env_parties() -> tuple[str, ...]:
  return test_runner.PARTY_IDS


async def test_pause_between_rounds_resumes_at_the_next_round(
  env: Env,
) -> None:
  env.bus = GatedBus('round.verified')
  await env.create(rounds=2, max_interventions_per_round=4)
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await asyncio.wait_for(env.bus.reached.wait(), 30)

  assert await runner.pause('d1') is True
  assert await status_of(env) == (DebateStatus.PAUSED, PAUSE)
  assert env.bus.of_type('intervention.cancelled') == []
  before = await interventions(env)
  assert {i.round_number for i in before} == {1}

  env.bus.release.set()
  await runner.resume('d1')
  await runner.wait('d1')

  assert (await status_of(env))[0] is DebateStatus.FINISHED
  after = await interventions(env)
  assert after[: len(before)] == before
  assert {i.round_number for i in after[len(before) :]} == {2}
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [r.status for r in rounds] == [RoundStatus.COMPLETED] * 2


async def test_pause_after_the_last_round_resumes_to_finished(
  env: Env,
) -> None:
  env.bus = GatedBus('round.verified')
  await env.create(rounds=1, max_interventions_per_round=4)
  llm = fake_llm()
  runner = env.runner(llm)
  await runner.start('d1')
  await asyncio.wait_for(env.bus.reached.wait(), 30)
  assert await runner.pause('d1') is True
  requests = len(llm.requests)

  env.bus.release.set()
  await runner.resume('d1')
  await runner.wait('d1')

  assert (await status_of(env))[0] is DebateStatus.FINISHED
  assert len(llm.requests) == requests
  assert statuses(env)[-2:] == ['running', 'finished']


async def test_repeated_pause_and_resume_never_duplicates_turns(
  env: Env,
) -> None:
  await env.create(
    parallel_openings=False, rounds=1, max_interventions_per_round=6
  )
  runner = env.runner(fake_llm(delay=0.005))
  await start_and_pause_mid_stream(env, runner)

  for _ in range(2):
    async with env.bus.subscribe('d1') as subscription:
      await runner.resume('d1')
      await until(subscription, lambda e: e.type == 'intervention.token')
    assert await runner.pause('d1') is True
    assert await status_of(env) == (DebateStatus.PAUSED, PAUSE)
  await runner.resume('d1')
  await runner.wait('d1')

  assert (await status_of(env))[0] is DebateStatus.FINISHED
  stored = await interventions(env)
  assert_turns_valid(stored, max_per_round=6, parties=len(env_parties()))
  cancelled = env.bus.of_type('intervention.cancelled')
  assert len(cancelled) == 3
  assert not {e.intervention_id for e in cancelled} & {i.id for i in stored}
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [r.status for r in rounds] == [RoundStatus.COMPLETED]


async def test_pause_is_idempotent_and_needs_a_running_debate(
  env: Env,
) -> None:
  await env.create(rounds=1)
  runner = env.runner(fake_llm(delay=0.005))
  # Nothing to pause before the debate starts.
  assert await runner.pause('d1') is False
  await start_and_pause_mid_stream(env, runner)
  events = len(env.bus.events)

  # Already paused: accepted, nothing changes.
  assert await runner.pause('d1') is True
  assert len(env.bus.events) == events
  assert await status_of(env) == (DebateStatus.PAUSED, PAUSE)
  assert await runner.pause('missing') is False


async def test_resume_is_refused_unless_paused_or_interrupted(
  env: Env,
) -> None:
  await env.create(rounds=1)
  runner = env.runner(fake_llm(delay=0.005))

  with pytest.raises(DebateNotResumableError):
    await runner.resume('d1')

  async with env.bus.subscribe('d1') as subscription:
    await runner.start('d1')
    await until(subscription, lambda e: e.type == 'intervention.token')
  with pytest.raises(DebateAlreadyRunningError):
    await runner.resume('d1')
  await runner.wait('d1')
  with pytest.raises(DebateNotResumableError):
    await runner.resume('d1')


async def test_resume_is_refused_when_the_budget_is_exhausted(
  env: Env,
) -> None:
  await env.create(rounds=1, max_cost_eur=Decimal('0.01'))
  runner = env.runner(fake_llm(delay=0.005))
  await start_and_pause_mid_stream(env, runner)
  await SqliteCostRepository(env.conn).save(spent('d1', Decimal('0.02')))

  with pytest.raises(DebateBudgetExhaustedError):
    await runner.resume('d1')

  assert await status_of(env) == (DebateStatus.PAUSED, PAUSE)
  assert not runner.is_running('d1')


def spent(debate_id: str, amount: Decimal) -> CostRecord:
  return CostRecord(
    debate_id=debate_id,
    agent_id='x',
    round_number=1,
    purpose='intervention',
    model='fake',
    usage=TokenUsage(prompt_tokens=1, completion_tokens=1),
    cost_eur=amount,
    accounting_status='actual',
    pricing_source='settings',
  )


def service_for(env: Env, runner: DebateRunner) -> ModeratorCommandService:
  return ModeratorCommandService(
    runner=runner,
    connect=lambda: open_database(env.settings.database_path),
  )


def command(type: Any, command_id: str | None = None) -> ModeratorCommand:
  return ModeratorCommand(type=type, command_id=command_id)


async def test_commands_pause_and_resume_after_persisting(env: Env) -> None:
  await env.create(rounds=1, max_interventions_per_round=4)
  runner = env.runner(fake_llm(delay=0.005))
  service = service_for(env, runner)
  async with env.bus.subscribe('d1') as subscription:
    await service.handle('d1', command('start'))
    await until(subscription, lambda e: e.type == 'intervention.token')

  paused = await service.handle('d1', command('pause', 'p-1'))
  assert paused.status == 'accepted'
  assert await status_of(env) == (DebateStatus.PAUSED, PAUSE)
  again = await service.handle('d1', command('pause', 'p-2'))
  assert again.status == 'accepted'

  resumed = await service.handle('d1', command('resume', 'r-1'))
  assert resumed.status == 'accepted'
  assert (await status_of(env))[0] in (
    DebateStatus.RUNNING,
    DebateStatus.FINISHED,
  )
  await runner.wait('d1')
  rejected = await service.handle('d1', command('pause', 'p-3'))
  assert (rejected.status, rejected.code) == ('rejected', 'not_running')
  late = await service.handle('d1', command('resume', 'r-2'))
  assert (late.status, late.code) == ('rejected', 'not_resumable')


async def test_concurrent_resumes_relaunch_once(env: Env) -> None:
  await env.create(rounds=1, max_interventions_per_round=6)
  runner = env.runner(fake_llm(delay=0.005))
  service = service_for(env, runner)
  await start_and_pause_mid_stream(env, runner)

  first, second = await asyncio.gather(
    service.handle('d1', command('resume', 'a')),
    service.handle('d1', command('resume', 'b')),
  )
  duplicate_a, duplicate_b = await asyncio.gather(
    service.handle('d1', command('resume', 'a')),
    service.handle('d1', command('resume', 'a')),
  )
  await runner.wait('d1')

  assert sorted([first.status, second.status]) == ['accepted', 'rejected']
  rejected = first if first.status == 'rejected' else second
  assert rejected.code == 'already_running'
  assert duplicate_a == duplicate_b == first
  resumed = [
    e for e in env.bus.of_type('round.started') if e.payload.get('resumed')
  ]
  assert len(resumed) == 1
  assert (await status_of(env))[0] is DebateStatus.FINISHED
  assert_turns_valid(
    await interventions(env), max_per_round=6, parties=len(env_parties())
  )


async def test_stop_from_paused_closes_the_round(env: Env) -> None:
  await env.create(rounds=1)
  runner = env.runner(fake_llm(delay=0.005))
  service = service_for(env, runner)
  await start_and_pause_mid_stream(env, runner)

  outcome = await service.handle('d1', command('stop', 's-1'))

  assert outcome.status == 'accepted'
  assert await status_of(env) == (DebateStatus.STOPPED, 'moderator_stop')
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [r.status for r in rounds] == [RoundStatus.CANCELLED]
  late = await service.handle('d1', command('resume', 'r-1'))
  assert late.code == 'not_resumable'


async def recover(env: Env) -> None:
  """What a fresh process does at startup, on new connections."""
  conn = await open_database(env.settings.database_path)
  try:
    async with open_checkpointer(env.settings.checkpoints_path) as saver:
      await reconcile_interrupted_debates(
        SqliteRecoveryRepository(conn), saver, RecordingBus()
      )
  finally:
    await conn.close()


async def _noop(*args: Any, **kwargs: Any) -> None:
  return None


@pytest.mark.parametrize('pausing', [True, False])
async def test_resume_after_a_restart_continues_the_cut_round(
  env: Env, pausing: bool
) -> None:
  await env.create(
    parallel_openings=False, rounds=1, max_interventions_per_round=4
  )
  llm = fake_llm(delay=0.005)
  first = env.runner(llm)
  async with env.bus.subscribe('d1') as subscription:
    await first.start('d1')
    await until(subscription, lambda e: e.type == 'intervention.completed')
    await until(subscription, lambda e: e.type == 'intervention.token')
  if pausing:
    await env.conn.execute(
      "UPDATE debates SET status = 'pausing', status_reason = ? WHERE id = ?",
      (PAUSE, 'd1'),
    )
    await env.conn.commit()
  # Process 1 "dies": its task is cleaned up without recording anything.
  first._settle = _noop  # type: ignore[method-assign]
  await first.stop('d1')
  before = await interventions(env)

  await recover(env)
  expected = (
    (DebateStatus.PAUSED, PAUSE)
    if pausing
    else (DebateStatus.INTERRUPTED, 'server_crash')
  )
  assert await status_of(env) == expected
  async with open_checkpointer(env.settings.checkpoints_path) as saver:
    second = DebateRunner(
      settings=env.settings,
      inner_llm=fake_llm(),
      sink=env.bus,
      checkpointer=saver,
    )
    # Never resumed by the restart itself.
    assert not second.is_running('d1')
    outcome = await service_for(env, second).handle(
      'd1', command('resume', 'r-1')
    )
    assert outcome.status == 'accepted'
    await second.wait('d1')

  assert (await status_of(env))[0] is DebateStatus.FINISHED
  after = await interventions(env)
  assert after[: len(before)] == before
  assert len(after) > len(before)
  assert_turns_valid(after, max_per_round=4, parties=len(env_parties()))
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [r.status for r in rounds] == [RoundStatus.COMPLETED]


async def test_resume_is_refused_after_a_checkpoint_mismatch(
  env: Env,
) -> None:
  await env.create(rounds=1)
  await env.conn.execute(
    "UPDATE debates SET status = 'interrupted',"
    " status_reason = 'server_crash:checkpoint_mismatch' WHERE id = 'd1'"
  )
  await env.conn.commit()
  runner = env.runner(fake_llm())

  with pytest.raises(DebateNotResumableError):
    await runner.resume('d1')
  outcome = await service_for(env, runner).handle(
    'd1', command('resume', 'r-1')
  )
  assert outcome.code == 'not_resumable'
