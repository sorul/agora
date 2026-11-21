"""Coordinator state and decisions: plain, frozen, JSON-serializable."""

import math
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from agora.debate.challenges import ChallengeKind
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


class PendingChallenge(BaseModel):
  """A pending challenge (see `agora.debate.challenges`), as the
  coordinator sees it; `id` orders them (oldest first)."""

  model_config = ConfigDict(frozen=True)

  id: int
  source: NonEmptyStr
  target: NonEmptyStr
  kind: ChallengeKind = 'challenge'
  round_number: Annotated[int, Field(ge=1)] = 1

  @property
  def is_reply_request(self) -> bool:
    return self.kind == 'reply_request'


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
  `moderator_directive` (a party id) is the target of the moderator's
  pending directed question.

  Challenge tracking (Phase 5, `challenge_tracking`): `challenges` are
  the debate's pending challenges, read from storage before every
  decision, so they carry across rounds, pauses and restarts; they then
  replace `pending_replies` in the selection rules. `exchange_pair` and
  `exchange_count` count the consecutive turns that answered a
  challenge between the same two parties (anti-loop, capped at
  `max_pair_exchanges`); `reply_requests_used` lists the parties whose
  reply request was consumed this round (at most one per round).
  `llm_calls` counts the hybrid coordinator's LLM calls this round (see
  `orchestration.hybrid_coordinator`). Every field has a default, so
  checkpoints written before Phase 5 load.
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
  challenges: tuple[PendingChallenge, ...] = ()
  challenge_tracking: bool = False
  max_pair_exchanges: Annotated[int, Field(ge=1)] = 2
  exchange_pair: tuple[str, ...] = ()
  exchange_count: Annotated[int, Field(ge=0)] = 0
  reply_requests_used: tuple[str, ...] = ()
  llm_calls: Annotated[int, Field(ge=0)] = 0
  repetition_flagged: tuple[str, ...] = ()
  circular_pairs: tuple[tuple[str, str], ...] = ()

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

  def pair_capped(self, a: str, b: str) -> bool:
    """`a` and `b` already exchanged `max_pair_exchanges` consecutive
    challenge answers, or fell into a circular exchange this round:
    another one would feed a loop."""
    pair = tuple(sorted((a, b)))
    if pair in self.circular_pairs:
      return True
    return (
      pair == self.exchange_pair
      and self.exchange_count >= self.max_pair_exchanges
    )

  def owed_challenges(self) -> tuple[PendingChallenge, ...]:
    """Pending challenges, questions and clarifications whose target may
    answer now (eligible, pair not capped), oldest first."""
    return tuple(
      c
      for c in sorted(self.challenges, key=lambda c: c.id)
      if not c.is_reply_request
      and c.target in self.party_ids
      and self.is_eligible(c.target)
      and not self.pair_capped(c.source, c.target)
    )

  def honorable_reply_requests(self) -> tuple[PendingChallenge, ...]:
    """Reply requests that may still grant their requester (the source)
    a turn, oldest first: not used this round, the requester eligible
    and either targeted by a challenge (pending, or a mention this
    round) or below the average number of turns this round."""
    average = len(self.interventions) / len(self.participants)
    targeted = {c.target for c in self.challenges if not c.is_reply_request}
    for turn in self.interventions:
      targeted.update(turn.addressed_to)
    return tuple(
      c
      for c in sorted(self.challenges, key=lambda c: c.id)
      if c.is_reply_request
      and c.source in self.party_ids
      and c.source not in self.reply_requests_used
      and self.is_eligible(c.source)
      and (c.source in targeted or self.count(c.source) < average)
    )

  def challenge_counts(self) -> dict[str, int]:
    """Pending challenges by kind (diagnostics)."""
    counts: dict[str, int] = {}
    for challenge in self.challenges:
      counts[challenge.kind] = counts.get(challenge.kind, 0) + 1
    return counts


def per_agent_cap(max_interventions_per_round: int, participants: int) -> int:
  """Maximum turns one participant may take in a round."""
  return math.ceil(max_interventions_per_round / participants) + 1


SpeakerReason = Literal[
  'moderator_priority',
  'pending_reply',
  'reply_request',
  'opening',
  'balance',
  # A balance tie the hybrid coordinator's LLM broke (`note` holds its
  # short operational reason).
  'balance_llm',
]
EndReason = Literal[
  'max_interventions',
  'all_spoke',
  'no_eligible_speaker',
  'no_rule_matched',
  # The moderator closed the round with `end_round` (never chosen by
  # `decide`; the graph forces it).
  'moderator_ended',
]


class SpeakerSelected(BaseModel):
  model_config = ConfigDict(frozen=True)

  kind: Literal['speaker_selected'] = 'speaker_selected'
  party_id: str
  reason: SpeakerReason
  note: str | None = None


class EndRound(BaseModel):
  model_config = ConfigDict(frozen=True)

  kind: Literal['end_round'] = 'end_round'
  reason: EndReason


Decision = SpeakerSelected | EndRound
