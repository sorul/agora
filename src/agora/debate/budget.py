"""Moderator budget changes: the `set_budget` payload and its history row.

`set_budget {max_cost_eur}` replaces the debate's cost limit
(`DebateConfig.max_cost_eur`). The payload is validated here, raising
`ModeratorInputRejectedError('invalid_payload', <Spanish message>)`:

- a JSON number (an integer or a decimal; booleans and strings are
  refused), finite (no NaN or infinity), greater than zero;
- at most `BUDGET_DECIMALS` decimal places (a ten-thousandth of a euro:
  fine enough for cheap models, coarse enough to read);
- at most the server cap (`Settings.max_budget_eur`), a guard against a
  typo turning into an unbounded spend.

The debate-aware rule (the new limit may not be below what is already
committed, `budget_below_committed`) belongs to the runner, which knows
the ledger and the live budget guard.
"""

import math
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agora.billing.models import format_eur
from agora.debate.errors import ModeratorInputRejectedError
from agora.shared.types import NonEmptyStr, UtcDatetime

BUDGET_DECIMALS = 4


def _reject(message: str) -> ModeratorInputRejectedError:
  return ModeratorInputRejectedError('invalid_payload', message)


def parse_budget(payload: dict[str, Any], *, cap: Decimal) -> Decimal:
  """The new limit in euros from `{max_cost_eur}`."""
  value = payload.get('max_cost_eur')
  if isinstance(value, bool) or not isinstance(value, int | float):
    raise _reject('El presupuesto debe ser un número de euros.')
  if isinstance(value, float) and not math.isfinite(value):
    raise _reject('El presupuesto debe ser un número finito.')
  # `repr` keeps the shortest decimal form of a float (2.5, not
  # 2.4999…), which is what the client wrote.
  amount = Decimal(repr(value))
  if amount <= 0:
    raise _reject('El presupuesto debe ser mayor que cero.')
  exponent = amount.normalize().as_tuple().exponent
  if isinstance(exponent, int) and -exponent > BUDGET_DECIMALS:
    raise _reject(
      f'El presupuesto admite como máximo {BUDGET_DECIMALS} decimales.'
    )
  if amount > cap:
    raise _reject(f'El presupuesto no puede superar los {format_eur(cap)} €.')
  return amount


def below_committed_message(committed: Decimal) -> str:
  return (
    'El nuevo presupuesto no puede ser inferior al coste ya comprometido'
    f' ({format_eur(committed)} €).'
  )


class BudgetChange(BaseModel):
  """One accepted change of a debate's cost limit (`budget_changes`).

  `committed_eur` is what was already committed when the change was
  applied (see `DebateRunner.set_budget`); `command_id` is `None` for a
  legacy command without an id.
  """

  model_config = ConfigDict(frozen=True)

  debate_id: NonEmptyStr
  previous_eur: Decimal
  new_eur: Decimal = Field(gt=0)
  committed_eur: Decimal = Field(ge=0)
  command_id: str | None = None
  created_at: UtcDatetime
