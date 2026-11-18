"""LangGraph state for a debate.

State holds JSON-serializable plain data only (no Pydantic domain models):
checkpoint serializers restrict which types may be deserialized, so domain
objects are converted at the graph boundary. `coordinator` and `decision`
are `model_dump(mode='json')` of the coordinator models.

`start_round` is the round `initialize` opens: 1 for a new debate, N+1
when the debate continues after the moderator decided on round N's failed
verification. Checkpoints written before it existed lack the key; readers
use `state.get('start_round', 1)`.
"""

from typing import Any, TypedDict


class DebateGraphState(TypedDict):
  debate_id: str
  coordinator: dict[str, Any] | None
  decision: dict[str, Any] | None
  next_sequence: int
  done: bool
  start_round: int


def initial_state(
  debate_id: str, *, start_round: int = 1, next_sequence: int = 1
) -> DebateGraphState:
  return {
    'debate_id': debate_id,
    'coordinator': None,
    'decision': None,
    'next_sequence': next_sequence,
    'done': False,
    'start_round': start_round,
  }
