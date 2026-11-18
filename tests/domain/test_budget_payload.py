"""`set_budget` payload validation (`agora.debate.budget`)."""

from decimal import Decimal
from typing import Any

import pytest

from agora.debate.budget import below_committed_message, parse_budget
from agora.debate.errors import ModeratorInputRejectedError

CAP = Decimal('100')


@pytest.mark.parametrize(
  ('value', 'expected'),
  [
    (5, Decimal('5')),
    (2.5, Decimal('2.5')),
    (0.0001, Decimal('0.0001')),
    (1.1, Decimal('1.1')),
    (100, Decimal('100')),
    (99.9999, Decimal('99.9999')),
  ],
)
def test_valid_amounts(value: Any, expected: Decimal) -> None:
  assert parse_budget({'max_cost_eur': value}, cap=CAP) == expected


@pytest.mark.parametrize(
  ('payload', 'fragment'),
  [
    ({}, 'número'),
    ({'max_cost_eur': None}, 'número'),
    ({'max_cost_eur': '5'}, 'número'),
    ({'max_cost_eur': True}, 'número'),
    ({'max_cost_eur': [5]}, 'número'),
    ({'max_cost_eur': float('nan')}, 'finito'),
    ({'max_cost_eur': float('inf')}, 'finito'),
    ({'max_cost_eur': 0}, 'mayor que cero'),
    ({'max_cost_eur': -1.5}, 'mayor que cero'),
    ({'max_cost_eur': 1.23456}, '4 decimales'),
    ({'max_cost_eur': 0.00001}, '4 decimales'),
    ({'max_cost_eur': 100.01}, '100 €'),
    ({'max_cost_eur': 10**9}, '100 €'),
  ],
)
def test_invalid_amounts(payload: dict[str, Any], fragment: str) -> None:
  with pytest.raises(ModeratorInputRejectedError) as raised:
    parse_budget(payload, cap=CAP)

  assert raised.value.code == 'invalid_payload'
  assert raised.value.message is not None
  assert fragment in raised.value.message


def test_below_committed_message_states_the_amount() -> None:
  message = below_committed_message(Decimal('0.0300'))

  assert '0.03 €' in message
