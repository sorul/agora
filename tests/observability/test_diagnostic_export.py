"""Payload cleaning of the diagnostic export."""

from agora.observability.diagnostic_export import clean_payload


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
