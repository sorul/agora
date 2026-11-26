"""Payload cleaning of the diagnostic export."""

from agora.observability.diagnostic_export import clean_payload
from agora.observability.redaction import REDACTED


def test_text_keys_are_dropped_at_any_depth_and_secrets_redacted() -> None:
  cleaned = clean_payload(
    {
      'rule': 'rotation',
      'Prompt': 'eres el portavoz',
      'items': [{'content': 'texto', 'id': 'a'}, {'Thinking': 'oculto'}],
      'nested': {'reasoning_content': 'pienso', 'count': 2},
      'api_key': 'plain-value',
    }
  )

  assert cleaned == {
    'rule': 'rotation',
    'items': [{'id': 'a'}, {}],
    'nested': {'count': 2},
    'api_key': REDACTED,
  }
