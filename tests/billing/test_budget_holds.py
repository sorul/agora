"""Aggregate (all-or-nothing) reservations for parallel calls."""

from decimal import Decimal

import pytest

from agora.billing.budget import BudgetExceededError, BudgetGuard
from agora.billing.metered import BUDGET_HOLD_METADATA
from agora.llm.fake import FakeLLM
from tests.billing.test_metered import MemoryCosts, make_client, make_request

# 4 prompt words + 10 max tokens at the test price, in EUR.
ESTIMATE = Decimal('0.0012')


def test_reserve_batch_is_all_or_nothing() -> None:
  guard = BudgetGuard(Decimal('1'), spent=Decimal('0.5'))

  with pytest.raises(BudgetExceededError) as refused:
    guard.reserve_batch({'a': Decimal('0.3'), 'b': Decimal('0.3')})

  assert refused.value.estimate_eur == Decimal('0.6')
  assert guard.committed == Decimal('0.5')
  assert guard.held == {}


def test_reserve_batch_holds_every_estimate() -> None:
  guard = BudgetGuard(Decimal('1'))

  total = guard.reserve_batch({'a': Decimal('0.3'), 'b': Decimal('0.2')})

  assert total == Decimal('0.5')
  assert guard.committed == Decimal('0.5')
  assert guard.held == {'a': Decimal('0.3'), 'b': Decimal('0.2')}


def test_a_hold_turns_into_the_call_reservation() -> None:
  guard = BudgetGuard(Decimal('1'))
  guard.reserve_batch({'a': Decimal('0.3'), 'b': Decimal('0.6')})

  # The batch took (almost) everything: only the hold makes room.
  guard.reserve(Decimal('0.3'), hold='a')

  assert guard.committed == Decimal('0.9')
  assert guard.held == {'b': Decimal('0.6')}
  with pytest.raises(BudgetExceededError):
    guard.reserve(Decimal('0.3'))


def test_a_larger_estimate_than_its_hold_is_refused_and_restored() -> None:
  guard = BudgetGuard(Decimal('1'))
  guard.reserve_batch({'a': Decimal('0.3'), 'b': Decimal('0.6')})

  with pytest.raises(BudgetExceededError):
    guard.reserve(Decimal('0.5'), hold='a')

  assert guard.held == {'a': Decimal('0.3'), 'b': Decimal('0.6')}
  assert guard.committed == Decimal('0.9')


def test_release_hold_is_idempotent() -> None:
  guard = BudgetGuard(Decimal('1'))
  guard.reserve_batch({'a': Decimal('0.3')})

  assert guard.release_hold('a') == Decimal('0.3')
  assert guard.release_hold('a') == Decimal('0')
  assert guard.committed == Decimal('0')


def test_estimate_matches_the_reserved_worst_case() -> None:
  client = make_client(FakeLLM(['x']))

  assert client.estimate(make_request()) == ESTIMATE


async def test_a_held_call_claims_its_hold_and_settles_exactly() -> None:
  budget = BudgetGuard(ESTIMATE * 2)
  costs = MemoryCosts()
  client = make_client(FakeLLM(['uno dos']), budget=budget, costs=costs)
  budget.reserve_batch({'i-7': ESTIMATE, 'i-8': ESTIMATE})

  await client.complete(make_request(**{BUDGET_HOLD_METADATA: 'i-7'}))

  assert budget.held == {'i-8': ESTIMATE}
  assert budget.spent == costs.records[0].cost_eur
  assert budget.committed == budget.spent + ESTIMATE
  assert budget.release_hold('i-8') == ESTIMATE
  assert budget.committed == budget.spent


async def test_a_held_call_that_fails_releases_its_reservation() -> None:
  budget = BudgetGuard(ESTIMATE)
  client = make_client(FakeLLM([]), budget=budget)
  budget.reserve_batch({'i-7': ESTIMATE})

  with pytest.raises(Exception):  # noqa: B017 - the fake is exhausted
    await client.complete(make_request(**{BUDGET_HOLD_METADATA: 'i-7'}))

  assert budget.held == {}
  # Settled as incomplete: only the prompt tokens were counted.
  assert budget.committed == budget.spent
  assert budget.spent < ESTIMATE
