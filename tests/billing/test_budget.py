from decimal import Decimal

import pytest

from agora.billing.budget import (
  BudgetBelowCommittedError,
  BudgetExceededError,
  BudgetGuard,
  WordTokenCounter,
  cost_eur,
  max_tokens_for_words,
)
from agora.billing.models import TokenUsage
from agora.billing.pricing import ModelPrice
from agora.llm.ports import ChatMessage

PRICE = ModelPrice(
  input_usd_per_token=Decimal('0.000001'),
  output_usd_per_token=Decimal('0.000003'),
  source='settings',
)


def test_cost_is_exact_and_converted_to_eur() -> None:
  usage = TokenUsage(prompt_tokens=1000, completion_tokens=333)

  cost = cost_eur(PRICE, usage, fx_usd_to_eur=Decimal('0.92'))

  # (1000 * 0.000001 + 333 * 0.000003) USD = 0.001999 USD
  assert cost == Decimal('0.00183908')


def test_max_tokens_for_words_rounds_up() -> None:
  assert max_tokens_for_words(300, Decimal('1.6')) == 480
  assert max_tokens_for_words(21, Decimal('1.6')) == 34


def test_word_token_counter() -> None:
  counter = WordTokenCounter(Decimal('1.5'))
  messages = (ChatMessage(role='user', content='uno dos tres'),)

  assert counter('any', messages) == 5


def test_guard_allows_within_budget_and_tracks_reservations() -> None:
  guard = BudgetGuard(Decimal('1.0'), spent=Decimal('0.4'))

  guard.reserve(Decimal('0.5'))

  assert guard.remaining == Decimal('0.1')
  guard.settle(Decimal('0.5'), actual=Decimal('0.2'))
  assert guard.spent == Decimal('0.6')
  assert guard.remaining == Decimal('0.4')


def test_guard_refuses_estimate_above_remaining() -> None:
  guard = BudgetGuard(Decimal('1.0'), spent=Decimal('0.9'))

  with pytest.raises(BudgetExceededError) as caught:
    guard.reserve(Decimal('0.2'))

  assert caught.value.reason == 'budget_exhausted'
  assert caught.value.estimate_eur == Decimal('0.2')
  assert caught.value.remaining_eur == Decimal('0.1')
  assert guard.remaining == Decimal('0.1')


def test_guard_accepts_estimate_equal_to_remaining() -> None:
  guard = BudgetGuard(Decimal('1.0'), spent=Decimal('0.5'))

  guard.reserve(Decimal('0.5'))

  assert guard.remaining == Decimal('0')


def test_release_returns_reservation() -> None:
  guard = BudgetGuard(Decimal('1.0'))
  guard.reserve(Decimal('0.7'))

  guard.release(Decimal('0.7'))

  assert guard.remaining == Decimal('1.0')
  assert guard.spent == Decimal('0')


def test_pricing_unavailable_error() -> None:
  guard = BudgetGuard(Decimal('1.0'))

  error = guard.pricing_unavailable('openai/x')

  assert error.reason == 'pricing_unavailable'
  assert error.estimate_eur is None
  assert error.remaining_eur == Decimal('1.0')
  assert 'openai/x' in str(error)


def test_committed_counts_spent_and_reserved() -> None:
  guard = BudgetGuard(Decimal('1'), spent=Decimal('0.2'))
  guard.reserve(Decimal('0.3'))

  assert guard.committed == Decimal('0.5')
  assert guard.remaining == Decimal('0.5')


def test_set_limit_raises_or_lowers_down_to_committed() -> None:
  guard = BudgetGuard(Decimal('1'), spent=Decimal('0.2'))
  guard.reserve(Decimal('0.3'))

  guard.set_limit(Decimal('3'))
  assert guard.remaining == Decimal('2.5')
  guard.set_limit(Decimal('0.5'))
  assert guard.remaining == 0
  with pytest.raises(BudgetExceededError):
    guard.reserve(Decimal('0.01'))


def test_set_limit_below_committed_is_refused() -> None:
  guard = BudgetGuard(Decimal('1'), spent=Decimal('0.2'))
  guard.reserve(Decimal('0.3'))

  with pytest.raises(BudgetBelowCommittedError) as raised:
    guard.set_limit(Decimal('0.49'))

  assert raised.value.committed_eur == Decimal('0.5')
  assert guard.max_cost_eur == Decimal('1')
