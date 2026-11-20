"""Pure budget arithmetic and the per-debate budget guard (EUR)."""

import math
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from typing import Literal

from agora.billing.models import TokenUsage
from agora.billing.pricing import ModelPrice
from agora.llm.ports import ChatMessage

TokenCounter = Callable[[str, Sequence[ChatMessage]], int]
"""Counts prompt tokens for `(model, messages)`."""

BudgetRefusalReason = Literal['budget_exhausted', 'pricing_unavailable']

DEFAULT_WORDS_TO_TOKENS = Decimal('1.6')


class BudgetExceededError(Exception):
  """A call was refused before reaching the provider.

  `estimate_eur` is `None` when the model has no known price.
  """

  def __init__(
    self,
    reason: BudgetRefusalReason,
    *,
    estimate_eur: Decimal | None,
    remaining_eur: Decimal,
    detail: str = '',
  ) -> None:
    message = f'{reason}: estimate={estimate_eur} remaining={remaining_eur}'
    super().__init__(f'{message} {detail}'.strip())
    self.reason: BudgetRefusalReason = reason
    self.estimate_eur = estimate_eur
    self.remaining_eur = remaining_eur


class BudgetBelowCommittedError(ValueError):
  """A new limit would be below the spend already committed."""

  def __init__(self, committed_eur: Decimal) -> None:
    super().__init__(f'committed={committed_eur}')
    self.committed_eur = committed_eur


def cost_eur(
  price: ModelPrice, usage: TokenUsage, *, fx_usd_to_eur: Decimal
) -> Decimal:
  """Exact cost of `usage` at `price`, converted to euros."""
  usd = (
    usage.prompt_tokens * price.input_usd_per_token
    + usage.completion_tokens * price.output_usd_per_token
  )
  return usd * fx_usd_to_eur


def max_tokens_for_words(words: int, words_to_tokens: Decimal) -> int:
  """Output token budget for a word limit, rounded up."""
  return math.ceil(words * words_to_tokens)


class WordTokenCounter:
  """Fallback token counter: whitespace words times a factor, rounded up."""

  def __init__(
    self, words_to_tokens: Decimal = DEFAULT_WORDS_TO_TOKENS
  ) -> None:
    self._factor = words_to_tokens

  def __call__(self, model: str, messages: Sequence[ChatMessage]) -> int:
    words = sum(len(message.content.split()) for message in messages)
    return math.ceil(words * self._factor)


class BudgetGuard:
  """Tracks spend and in-flight reservations against a EUR limit.

  A call reserves its worst-case estimate first; afterwards the
  reservation is settled with the actual cost or released on failure.
  Reservations keep concurrent calls from overspending together.

  Parallel calls that must all start or none (the parallel openings)
  reserve their estimates together first (`reserve_batch`, all or
  nothing) as *holds* keyed by the caller. A call carrying a hold key
  turns that hold into its own reservation (`reserve(..., hold=key)`):
  the held amount is released and the call's estimate reserved in one
  synchronous step, so no other reservation can take the room between.
  Holds never claimed (a call cancelled before it started) are given
  back with `release_hold`.
  """

  def __init__(
    self, max_cost_eur: Decimal, *, spent: Decimal = Decimal('0')
  ) -> None:
    self.max_cost_eur = max_cost_eur
    self.spent = spent
    self._reserved = Decimal('0')
    self._held: dict[str, Decimal] = {}

  @property
  def held(self) -> dict[str, Decimal]:
    """Holds not yet claimed nor released (a copy), by key."""
    return dict(self._held)

  @property
  def committed(self) -> Decimal:
    """Spent plus reserved for calls in flight."""
    return self.spent + self._reserved

  @property
  def remaining(self) -> Decimal:
    return self.max_cost_eur - self.committed

  def set_limit(self, max_cost_eur: Decimal) -> None:
    """Replace the limit; refused (`BudgetBelowCommittedError`) below
    what is already committed. Synchronous, so no reservation can land
    between the check and the change."""
    committed = self.committed
    if max_cost_eur < committed:
      raise BudgetBelowCommittedError(committed)
    self.max_cost_eur = max_cost_eur

  def reserve(self, estimate_eur: Decimal, *, hold: str | None = None) -> None:
    """Reserve `estimate_eur` or raise `BudgetExceededError`.

    With `hold`, the hold of that key (if any) is released first and
    counts towards the room; on refusal it is kept as it was."""
    held = Decimal('0') if hold is None else self._held.pop(hold, Decimal('0'))
    self._reserved -= held
    if estimate_eur > self.remaining:
      self._reserved += held
      if hold is not None and held:
        self._held[hold] = held
      raise BudgetExceededError(
        'budget_exhausted',
        estimate_eur=estimate_eur,
        remaining_eur=self.remaining,
      )
    self._reserved += estimate_eur

  def reserve_batch(self, estimates: Mapping[str, Decimal]) -> Decimal:
    """Hold every estimate (keyed) at once, or none: raises
    `BudgetExceededError` (with the aggregate as estimate) when their
    sum exceeds the remaining budget. Returns the aggregate."""
    total = sum(estimates.values(), Decimal('0'))
    if total > self.remaining:
      raise BudgetExceededError(
        'budget_exhausted',
        estimate_eur=total,
        remaining_eur=self.remaining,
        detail=f'batch={len(estimates)}',
      )
    self._reserved += total
    for key, amount in estimates.items():
      self._held[key] = self._held.get(key, Decimal('0')) + amount
    return total

  def release_hold(self, key: str) -> Decimal:
    """Give back the hold of `key`; nothing when already claimed or
    released. Returns the amount released."""
    amount = self._held.pop(key, Decimal('0'))
    self._reserved -= amount
    return amount

  def settle(self, reserved_eur: Decimal, *, actual: Decimal) -> None:
    self._reserved -= reserved_eur
    self.spent += actual

  def release(self, reserved_eur: Decimal) -> None:
    self._reserved -= reserved_eur

  def pricing_unavailable(self, model: str) -> BudgetExceededError:
    return BudgetExceededError(
      'pricing_unavailable',
      estimate_eur=None,
      remaining_eur=self.remaining,
      detail=f'model={model}',
    )
