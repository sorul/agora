"""Debate domain models."""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from agora.knowledge.models import Citation
from agora.shared.types import NonEmptyStr, UtcDatetime, utc_now

NonNegativeInt = Annotated[int, Field(ge=0)]


class DebateStatus(StrEnum):
  CREATED = 'created'
  RUNNING = 'running'
  PAUSED = 'paused'
  STOPPED = 'stopped'
  FINISHED = 'finished'


class InterventionKind(StrEnum):
  OPENING = 'opening'
  REPLY = 'reply'
  MODERATOR = 'moderator'


class DebateConfig(BaseModel):
  """Tunable limits of a debate, validated on construction."""

  model_config = ConfigDict(frozen=True)

  rounds: Annotated[int, Field(ge=1)] = 3
  max_interventions_per_round: Annotated[int, Field(ge=1)] = 6
  max_intervention_tokens: Annotated[int, Field(ge=50)] = 400
  parallel_openings: bool = True
  web_search_enabled: bool = False
  memory_recent_interventions: Annotated[int, Field(ge=1)] = 10
  memory_summary_enabled: bool = True
  max_cost_eur: Annotated[Decimal, Field(gt=0)] = Decimal('1.0')


def _unique_parties(party_ids: tuple[str, ...]) -> tuple[str, ...]:
  if len(set(party_ids)) != len(party_ids):
    raise ValueError('party_ids must be unique')
  return party_ids


PartyIds = Annotated[
  tuple[NonEmptyStr, ...],
  Field(min_length=2),
  AfterValidator(_unique_parties),
]


class Debate(BaseModel):
  """A debate between at least two distinct parties on one topic."""

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  topic: NonEmptyStr
  party_ids: PartyIds
  config: DebateConfig = DebateConfig()
  status: DebateStatus = DebateStatus.CREATED
  created_at: UtcDatetime = Field(default_factory=utc_now)


class Intervention(BaseModel):
  """A single statement made during a debate."""

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  debate_id: NonEmptyStr
  round_number: NonNegativeInt
  sequence: NonNegativeInt
  speaker_id: NonEmptyStr
  kind: InterventionKind
  content: str
  addressed_to: tuple[str, ...] = ()
  citations: tuple[Citation, ...] = ()
  created_at: UtcDatetime = Field(default_factory=utc_now)
