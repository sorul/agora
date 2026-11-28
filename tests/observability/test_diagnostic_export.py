"""Payload cleaning of the diagnostic export."""

from typing import get_args

from agora.debate.challenges import ChallengeKind
from agora.observability.diagnostic_export import clean_payload
from agora.verification.models import VerificationStatus


def test_only_the_known_keys_of_a_kind_are_kept_at_any_depth() -> None:
  cleaned = clean_payload(
    'speaker_selected',
    {
      'rule': 'rotation',
      'Prompt': 'eres el portavoz',
      'claim': 'texto libre',
      'ambiguity': {'candidates': ['a', 'b'], 'reasoning_content': 'pienso'},
      'llm_rejected': {'cause': 'invalid', 'note': 'texto'},
    },
  )

  assert cleaned == {
    'rule': 'rotation',
    'ambiguity': {'candidates': ['a', 'b']},
    'llm_rejected': {'cause': 'invalid'},
  }


def test_unknown_kinds_export_no_payload_and_values_are_redacted() -> None:
  assert clean_payload('unknown', {'reason': 'x', 'count': 2}) == {}
  cleaned = clean_payload(
    'execution_failed', {'reason': 'Bearer sk-abcdefghijklmnop1234'}
  )
  assert cleaned['reason'] != 'Bearer sk-abcdefghijklmnop1234'


def test_every_verdict_status_count_is_kept() -> None:
  verdicts = {status.value: n for n, status in enumerate(VerificationStatus)}

  cleaned = clean_payload('verification', {'verdicts': verdicts})

  assert cleaned == {'verdicts': verdicts}


def test_every_pending_challenge_kind_is_kept() -> None:
  pending = {kind: 1 for kind in get_args(ChallengeKind)}

  cleaned = clean_payload('speaker_selected', {'pending_challenges': pending})

  assert cleaned == {'pending_challenges': pending}
