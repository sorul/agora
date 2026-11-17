"""LangGraph state for a debate.

State holds JSON-serializable plain data only (no Pydantic domain models):
checkpoint serializers restrict which types may be deserialized, so domain
objects are converted at the graph boundary.
"""

import operator
from typing import Annotated, TypedDict


class Turn(TypedDict):
  speaker_id: str
  kind: str
  content: str


class DebateGraphState(TypedDict):
  debate_id: str
  topic: str
  speaker_ids: list[str]
  turns: Annotated[list[Turn], operator.add]
