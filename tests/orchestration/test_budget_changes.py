"""Moderator budget changes (`set_budget`) on the runner and the command
service (FakeLLM, SQLite under `tmp_path`)."""

import asyncio
from decimal import Decimal
from typing import Any

import pytest

from agora.api.queries import load_debate_detail
from agora.billing.models import format_eur
from agora.debate.commands import ModeratorCommand
from agora.debate.errors import ModeratorInputRejectedError
from agora.debate.models import DebateStatus
from agora.orchestration.commands import ModeratorCommandService
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.budget_repository import SqliteBudgetRepository
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import open_database
from tests.orchestration import test_runner
from tests.orchestration.test_pause_resume import (
  GatedBus,
  assert_turns_valid,
  interventions,
  spent,
  start_and_pause_mid_stream,
  status_of,
)
from tests.orchestration.test_runner import Env, fake_llm, run_until

env = test_runner.env
pytestmark = test_runner.NO_THREAD_ERRORS


def service_for(env: Env, runner: DebateRunner) -> ModeratorCommandService:
  env.track(runner)
  return ModeratorCommandService(
    runner=runner,
    connect=lambda: open_database(env.settings.database_path),
  )


def set_budget(amount: Any, command_id: str | None = 'b-1') -> ModeratorCommand:
  return ModeratorCommand(
    type='set_budget',
    command_id=command_id,
    payload={'max_cost_eur': amount},
  )


def priced(env: Env, usd_per_1k: str = '1') -> None:
  env.settings = env.settings.model_copy(
    update={'fake_price_usd_per_1k_tokens': Decimal(usd_per_1k)}
  )


async def history(env: Env) -> list[tuple[Decimal, Decimal, str | None]]:
  return [
    (c.previous_eur, c.new_eur, c.command_id)
    for c in await SqliteBudgetRepository(env.conn).list_changes('d1')
  ]


async def test_below_committed_is_rejected_with_the_amount(env: Env) -> None:
  await env.create(max_cost_eur=Decimal('1'))
  costs = SqliteCostRepository(env.conn)
  await costs.save(spent('d1', Decimal('0.02')))
  pending = spent('d1', Decimal('0.01')).model_copy(
    update={'accounting_status': 'pending', 'estimated': True}
  )
  await costs.save(pending)
  service = service_for(env, env.runner(fake_llm()))

  record = await service.handle('d1', set_budget(0.0299))

  assert (record.status, record.code) == ('rejected', 'budget_below_committed')
  assert record.message is not None
  assert '0.03 €' in record.message
  assert (await env.debate()).config.max_cost_eur == Decimal('1')
  assert await history(env) == []
  assert env.bus.of_type('budget.updated') == []
  # Exactly the committed amount is accepted (nothing left to spend).
  accepted = await service.handle('d1', set_budget(0.03, 'b-2'))
  assert accepted.status == 'accepted'


async def test_increase_is_persisted_announced_and_never_resumes(
  env: Env,
) -> None:
  await env.create(max_cost_eur=Decimal('0.01'))
  runner = env.runner(fake_llm(delay=0.005))
  await start_and_pause_mid_stream(env, runner)
  await SqliteCostRepository(env.conn).save(spent('d1', Decimal('0.004')))
  committed = await SqliteCostRepository(env.conn).total_for_debate('d1')
  service = service_for(env, runner)

  record = await service.handle('d1', set_budget(2.5))
  await asyncio.sleep(0.05)

  assert record.status == 'accepted'
  assert await status_of(env) == (DebateStatus.PAUSED, 'moderator_pause')
  assert not runner.is_running('d1')
  assert (await env.debate()).config.max_cost_eur == Decimal('2.5')
  assert await history(env) == [(Decimal('0.01'), Decimal('2.5'), 'b-1')]
  [event] = env.bus.of_type('budget.updated')
  assert event.payload == {
    'max_cost_eur': '2.5',
    'previous_eur': '0.01',
    'committed_eur': str(committed.normalize()),
    'remaining_eur': str((Decimal('2.5') - committed).normalize()),
    'command_id': 'b-1',
  }


async def test_duplicate_set_budget_is_applied_once(env: Env) -> None:
  await env.create()
  service = service_for(env, env.runner(fake_llm()))

  first, second = await asyncio.gather(
    service.handle('d1', set_budget(3)),
    service.handle('d1', set_budget(3)),
  )
  replay = await service.handle('d1', set_budget(7))

  assert first == second == replay
  assert await history(env) == [(Decimal('1.0'), Decimal('3'), 'b-1')]
  assert len(env.bus.of_type('budget.updated')) == 1
  assert (await env.debate()).config.max_cost_eur == Decimal('3')


@pytest.mark.parametrize(
  'amount', [float('nan'), -1, 0, '5', True, None, 1.23456, 100.5]
)
async def test_invalid_payloads_are_rejected(env: Env, amount: Any) -> None:
  await env.create()
  service = service_for(env, env.runner(fake_llm()))

  record = await service.handle('d1', set_budget(amount))

  assert (record.status, record.code) == ('rejected', 'invalid_payload')
  assert record.message
  assert await history(env) == []


async def test_a_terminal_debate_rejects_set_budget(env: Env) -> None:
  await env.create()
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await run_until(env, runner, rounds=1)
  assert (await env.debate()).status is DebateStatus.STOPPED

  record = await service_for(env, runner).handle('d1', set_budget(5))

  assert record.code == 'not_running'
  assert await history(env) == []


async def test_exhausted_budget_then_set_budget_and_resume_finishes(
  env: Env,
) -> None:
  priced(env)
  # Room for the first documentary turns only.
  await env.create(
    max_cost_eur=Decimal('3.0'),
    max_words_per_intervention=30,
  )
  runner = env.runner(fake_llm())
  service = service_for(env, runner)
  await runner.start('d1')
  await run_until(env, runner, rounds=1)
  assert await status_of(env) == (DebateStatus.PAUSED, 'budget_exhausted')
  before = await interventions(env)
  # Without a new limit a resume pauses again before any new turn.
  await service.handle('d1', ModeratorCommand(type='resume', command_id='r-0'))
  await run_until(env, runner, rounds=1)
  assert await status_of(env) == (DebateStatus.PAUSED, 'budget_exhausted')
  assert await interventions(env) == before
  spent = await SqliteCostRepository(env.conn).total_for_debate('d1')

  assert (await service.handle('d1', set_budget(100))).status == 'accepted'
  assert await status_of(env) == (DebateStatus.PAUSED, 'budget_exhausted')
  resumed = await service.handle(
    'd1', ModeratorCommand(type='resume', command_id='r-1')
  )
  await run_until(env, runner, rounds=1)

  assert resumed.status == 'accepted'
  assert (await status_of(env))[0] is DebateStatus.STOPPED
  stored = await interventions(env)
  assert stored[: len(before)] == before
  # Resuming finishes round 1: every party has its opening. The exact
  # count is not pinned: a scripted question may add a reply turn.
  assert len(stored) > len(before)
  openers = {i.speaker_id for i in stored if i.round_number == 1}
  assert len(openers) == 4
  assert_turns_valid(stored)
  total = await SqliteCostRepository(env.conn).total_for_debate('d1')
  assert spent < total <= Decimal('100')


async def test_a_live_run_applies_a_lower_limit_at_once(env: Env) -> None:
  priced(env, '0.01')
  await env.create(parallel_openings=False, max_cost_eur=Decimal('5'))
  bus = GatedBus('intervention.completed')
  env.bus = bus
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await asyncio.wait_for(bus.reached.wait(), 30)
  # Held after the first turn: no call is in flight.
  guard = runner._runs['d1'].context.budget  # type: ignore[union-attr]
  assert guard is not None
  committed = guard.committed
  assert committed > 0

  with pytest.raises(ModeratorInputRejectedError) as raised:
    await runner.set_budget('d1', committed - Decimal('0.000001'))
  assert raised.value.code == 'budget_below_committed'
  change = await runner.set_budget('d1', committed, command_id='b-1')
  assert guard.max_cost_eur == committed
  assert change.committed_eur == committed
  bus.release.set()
  await run_until(env, runner, rounds=1)

  # The next call was refused against the new limit.
  assert await status_of(env) == (DebateStatus.PAUSED, 'budget_exhausted')
  assert len(await interventions(env)) == 1
  total = await SqliteCostRepository(env.conn).total_for_debate('d1')
  assert total == committed
  assert (await env.debate()).config.max_cost_eur == committed


async def test_live_committed_amount_is_exposed(env: Env) -> None:
  """Reservations in flight count: snapshot/detail `costs.committed_eur`
  and `cost.updated.committed_eur` give the `set_budget` lower bound."""
  priced(env, '0.01')
  await env.create(parallel_openings=False, max_cost_eur=Decimal('5'))
  bus = GatedBus('intervention.completed')
  env.bus = bus
  runner = env.runner(fake_llm())
  assert runner.committed_eur('d1') is None
  await runner.start('d1')
  await asyncio.wait_for(bus.reached.wait(), 30)
  guard = runner._runs['d1'].context.budget  # type: ignore[union-attr]
  assert guard is not None
  ledger = await SqliteCostRepository(env.conn).total_for_debate('d1')
  # Stand-in for a call in flight (held between turns, none is).
  guard.reserve(Decimal('0.25'))
  try:
    live = runner.committed_eur('d1')
    assert live == ledger + Decimal('0.25')
    detail = await load_debate_detail(
      env.conn,
      'd1',
      live_committed_eur=live,
      max_budget_cap_eur=runner.max_budget_eur,
    )
    assert detail is not None
    assert detail.costs.total_eur == format_eur(ledger)
    assert Decimal(detail.costs.committed_eur) == live
    assert Decimal(detail.costs.remaining_eur) == Decimal('5') - live
    assert detail.costs.max_budget_cap_eur == '100'
    with pytest.raises(ModeratorInputRejectedError) as raised:
      await runner.set_budget('d1', ledger + Decimal('0.1'))
    assert raised.value.code == 'budget_below_committed'
  finally:
    guard.release(Decimal('0.25'))
  bus.release.set()
  await run_until(env, runner, rounds=1)

  assert runner.committed_eur('d1') is None
  updates = [e.payload for e in bus.of_type('cost.updated')]
  assert updates
  for payload in updates:
    assert Decimal(payload['committed_eur']) >= Decimal(payload['total_eur'])
  detail = await load_debate_detail(env.conn, 'd1')
  assert detail is not None
  # Without a live run the committed amount is the ledger total.
  assert detail.costs.committed_eur == detail.costs.total_eur
  assert detail.costs.max_budget_cap_eur is None


async def test_a_live_run_applies_a_higher_limit_at_once(env: Env) -> None:
  priced(env)
  # Room for the first documentary turns only.
  await env.create(
    max_cost_eur=Decimal('3.0'),
    max_words_per_intervention=30,
  )
  bus = GatedBus('intervention.completed')
  env.bus = bus
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await asyncio.wait_for(bus.reached.wait(), 30)
  ctx = runner._runs['d1'].context
  assert ctx is not None and ctx.budget is not None

  await runner.set_budget('d1', Decimal('100'))
  assert ctx.budget.max_cost_eur == Decimal('100')
  assert ctx.debate.config.max_cost_eur == Decimal('100')
  bus.release.set()
  await run_until(env, runner, rounds=1)

  # Without the change the same debate pauses after its first turns
  # (see `test_exhausted_budget_then_set_budget_and_resume_finishes`).
  assert (await status_of(env))[0] is DebateStatus.STOPPED
  assert len(await interventions(env)) == 4
  costs = env.bus.of_type('cost.updated')
  assert costs[-1].payload['max_cost_eur'] == '100'
