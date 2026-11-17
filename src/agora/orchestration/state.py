"""LangGraph state for a debate.

State holds JSON-serializable plain data only (no Pydantic domain models):
checkpoint serializers restrict which types may be deserialized, so domain
objects are converted at the graph boundary. `coordinator` and `decision`
are `model_dump(mode='json')` of the coordinator models.
"""

from typing import Any, TypedDict


class DebateGraphState(TypedDict):
  debate_id: str
  coordinator: dict[str, Any] | None
  decision: dict[str, Any] | None
  next_sequence: int
  done: bool


def initial_state(debate_id: str) -> DebateGraphState:
  return {
    'debate_id': debate_id,
    'coordinator': None,
    'decision': None,
    'next_sequence': 1,
    'done': False,
  }
