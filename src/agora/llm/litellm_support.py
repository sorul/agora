"""Single import point for litellm, configured safely before first use.

- Uses the price map bundled with the installed litellm version instead of
  fetching a remote one at import time (deterministic, no network on
  startup). Set `LITELLM_LOCAL_MODEL_COST_MAP=False` to opt out.
- Silences litellm's debug output and message logging so prompts and
  credentials never reach our logs.
"""

import logging
import os

os.environ.setdefault('LITELLM_LOCAL_MODEL_COST_MAP', 'True')

import litellm

litellm.suppress_debug_info = True
litellm.turn_off_message_logging = True
for _name in ('LiteLLM', 'LiteLLM Router', 'LiteLLM Proxy'):
  logging.getLogger(_name).setLevel(logging.WARNING)

__all__ = ['litellm']
