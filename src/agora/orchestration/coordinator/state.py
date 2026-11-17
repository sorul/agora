"""Coordinator state and decisions: plain, frozen, JSON-serializable."""

import math
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from agora.personas.models import Acronym
from agora.shared.types import NonEmptyStr


class ParticipantRef(BaseModel):
  model_config = ConfigDict(frozen=True)

  party_id: NonEmptyStr
  acronym: Acronym


class TurnRecord(BaseModel):
  """One completed intervention of the current round."""

  model_config = ConfigDict(frozen=True)

  speaker: NonEmptyStr
  addressed_to: tuple[str, ...] = ()


class PendingReply(BaseModel):
  """`party_id` was addressed by `requested_by` and owes a reply."""

  model_config = ConfigDict(frozen=True)

  party_id: NonEmptyStr
  requested_by: NonEmptyStr


def _unique_participants(
  participants: tuple[ParticipantRef, ...],
) -> tuple[ParticipantRef, ...]:
  ids = [p.party_id for p in participants]
  acronyms = [p.acronym for p in participants]
  if len(set(ids)) != len(ids) or len(set(acronyms)) != len(acronyms):
    raise ValueError('participants must have unique ids and acronyms')
  return participants


class CoordinatorState(BaseModel):
  """Everything the coordinator needs to pick the next speaker.

  `participants` is the configured speaking order. `interventions` and
  `pending_replies` cover the current round only; `last_speaker`,
  `turn_counter` and `last_spoken_turn` span the whole debate.
  `moderator_directive` (a party id) exists for extensibility and is only
  set by tests in Phase 1.
  """

  model_config = ConfigDict(frozen=True)

  participants: Annotated[
    tuple[ParticipantRef, ...],
    Field(min_length=2),
    AfterValidator(_unique_participants),
  ]
  round_number: Annotated[int, Field(ge=1)]
  max_interventions_per_round: Annotated[int, Field(ge=1)]
  interventions: tuple[TurnRecord, ...] = ()
  pending_replies: tuple[PendingReply, ...] = ()
  last_speaker: str | None = None
  turn_counter: Annotated[int, Field(ge=0)] = 0
  last_spoken_turn: dict[str, int] = Field(default_factory=dict)
  moderator_directive: str | None = None

  @property
  def party_ids(self) -> tuple[str, ...]:
    return tuple(p.party_id for p in self.participants)

  @property
  def cap(self) -> int:
    return per_agent_cap(
      self.max_interventions_per_round, len(self.participants)
    )

  def count(self, party_id: str) -> int:
    return sum(1 for turn in self.interventions if turn.speaker == party_id)

  def is_eligible(self, party_id: str) -> bool:
    """Below the per-agent cap for this round (monopoly guard)."""
    return self.count(party_id) < self.cap

  def eligible(self) -> tuple[str, ...]:
    return tuple(p for p in self.party_ids if self.is_eligible(p))

  def would_repeat(self, party_id: str) -> bool:
    """Speaking now is a consecutive turn while someone else could speak."""
    if party_id != self.last_speaker:
      return False
    return any(other != party_id for other in self.eligible())


def per_agent_cap(max_interventions_per_round: int, participants: int) -> int:
  """Maximum turns one participant may take in a round."""
  return math.ceil(max_interventions_per_round / participants) + 1


SpeakerReason = Literal[
  'moderator_priority', 'pending_reply', 'opening', 'balance'
]
EndReason = Literal[
  'max_interventions', 'all_spoke', 'no_eligible_speaker', 'no_rule_matched'
]


class SpeakerSelected(BaseModel):
  model_config = ConfigDict(frozen=True)

  kind: Literal['speaker_selected'] = 'speaker_selected'
  party_id: str
  reason: SpeakerReason


class EndRound(BaseModel):
  model_config = ConfigDict(frozen=True)

  kind: Literal['end_round'] = 'end_round'
  reason: EndReason


Decision = SpeakerSelected | EndRound
