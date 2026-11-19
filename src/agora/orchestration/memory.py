"""What one turn remembers of the persisted transcript.

`select_turn_memory` is a pure function of the transcript before the
turn (every row whose sequence is lower than the turn's own):

- `topic`: the current topic (`agora.debate.moderation.current_topic`);
  `previous_topic` is the one it replaced, only after a change.
- `recent`: the last `memory_recent_interventions` party turns. After a
  topic change the turns after the change come first: at most
  `TOPIC_CHANGE_CARRYOVER` earlier turns are kept (the most recent
  ones), so old context cannot dominate the new topic.
- `moderator`: the moderator messages inside that window (after the
  latest topic change, and not older than the oldest recent turn), at
  most `MODERATOR_MESSAGES_LIMIT`, plus the message addressed to the
  speaker that it has not answered yet (`directed`), however old. A run
  passes `directed` explicitly: the moderator row of the pending
  directed question this turn answers (see
  `orchestration.directed_questions.question_for_turn`), so the prompt
  presents exactly that question; without it, it is derived from the
  transcript (`pending_message_for`).
- `query_context`: the turns the retrieval query may use (only those
  after the latest topic change), never moderator rows.

Moderator rows never count as turns: they are prompt context, never
evidence (see `agora.orchestration.prompts`).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Final, Literal

from agora.debate.models import Intervention, InterventionKind
from agora.debate.moderation import current_topic, pending_message_for
from agora.orchestration.prompts import ModeratorContext


class _Derive(Enum):
  FROM_TRANSCRIPT = 'from_transcript'


DERIVE: Final = _Derive.FROM_TRANSCRIPT
DeriveDirected = Literal[_Derive.FROM_TRANSCRIPT]

TOPIC_CHANGE_CARRYOVER = 2
MODERATOR_MESSAGES_LIMIT = 3


@dataclass(frozen=True)
class TurnMemory:
  topic: str
  recent: tuple[Intervention, ...]
  query_context: tuple[Intervention, ...]
  moderator: tuple[Intervention, ...] = ()
  directed: Intervention | None = None
  previous_topic: str | None = None
  # Party interventions the shown moderator messages refer to, by id.
  references: dict[str, Intervention] = field(default_factory=dict)

  def moderator_context(self) -> ModeratorContext:
    return ModeratorContext(
      messages=self.moderator,
      directed=self.directed,
      previous_topic=self.previous_topic,
      references=self.references,
    )


def select_turn_memory(
  transcript: Sequence[Intervention],
  *,
  initial_topic: str,
  speaker_id: str,
  recent_limit: int,
  directed: Intervention | DeriveDirected | None = DERIVE,
) -> TurnMemory:
  changes = [i for i in transcript if i.kind is InterventionKind.TOPIC_CHANGE]
  turns = [i for i in transcript if i.is_party_turn]
  floor = changes[-1].sequence if changes else 0
  after = [t for t in turns if t.sequence > floor][-recent_limit:]
  carry = min(TOPIC_CHANGE_CARRYOVER, recent_limit - len(after))
  before = [t for t in turns if t.sequence <= floor]
  recent = (before[-carry:] if changes and carry > 0 else []) + after
  if recent:
    floor = max(floor, recent[0].sequence - 1)
  if directed is DERIVE:
    directed = pending_message_for(transcript, speaker_id)
  messages = [
    i
    for i in transcript
    if i.kind is InterventionKind.MODERATOR and i.sequence > floor
  ][-MODERATOR_MESSAGES_LIMIT:]
  if directed is not None and directed not in messages:
    messages = sorted([*messages, directed], key=lambda i: i.sequence)
  by_id = {i.id: i for i in turns}
  references = {
    ref: by_id[ref]
    for ref in (m.refers_to_intervention_id for m in messages)
    if ref is not None and ref in by_id
  }
  previous = None
  if changes:
    previous = changes[-2].content if len(changes) > 1 else initial_topic
  return TurnMemory(
    topic=current_topic(initial_topic, transcript),
    recent=tuple(recent),
    query_context=tuple(after),
    moderator=tuple(messages),
    directed=directed,
    previous_topic=previous,
    references=references,
  )
