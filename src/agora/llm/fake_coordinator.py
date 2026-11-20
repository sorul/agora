"""Deterministic hybrid-coordinator responder for the `fake` backend.

Answers `coordination` requests (see `orchestration.hybrid_coordinator`)
by reading the prompt's `Elige exactamente uno de: @A, @B.` line. The
`mode` selects the answer, so tests can drive every validation path:

- `valid` (default): the first listed candidate (the deterministic
  balance choice, so offline debates keep their turn order) and a short
  operational reason;
- `invalid_speaker`: an acronym that is not a participant;
- `malformed`: text that is not JSON;
- `long_reason`: a valid speaker with a reason over the limit;
- `timeout`: a valid answer, but `delay_for` makes `FakeLLM` wait
  `delay_seconds` first, longer than any sane coordinator timeout.

Never makes a network call.
"""

import json
import re
from typing import Literal

from agora.llm.ports import LLMRequest

COORDINATION_PURPOSE = 'coordination'
CoordinatorMode = Literal[
  'valid', 'invalid_speaker', 'malformed', 'long_reason', 'timeout'
]

_CHOICES = re.compile(r'^Elige exactamente uno de: (?P<list>.+)\.$', re.M)
_ACRONYM = re.compile(r'@([A-Z][A-Z0-9]{1,9})')


class FakeCoordinatorResponder:
  """Callable `Responder` for `coordination` requests."""

  def __init__(
    self, mode: CoordinatorMode = 'valid', *, delay_seconds: float = 60.0
  ) -> None:
    self.mode: CoordinatorMode = mode
    self._delay = delay_seconds

  def __call__(self, request: LLMRequest) -> str:
    if self.mode == 'malformed':
      return 'Creo que debería hablar el primero.'
    found = _CHOICES.search(request.messages[-1].content)
    listed = _ACRONYM.findall(found.group('list')) if found else []
    speaker = listed[0] if listed else ''
    reason = 'Responde a la intervención anterior sobre el tema actual.'
    if self.mode == 'invalid_speaker':
      speaker = 'ZZZ'
    elif self.mode == 'long_reason':
      reason = 'motivo ' * 40
    return json.dumps({'speaker': speaker, 'reason': reason})

  def delay_for(self, request: LLMRequest) -> float:
    """Seconds `FakeLLM` waits before answering `request`."""
    if self.mode != 'timeout':
      return 0.0
    if request.metadata.get('purpose') != COORDINATION_PURPOSE:
      return 0.0
    return self._delay
