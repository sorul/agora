"""Debate domain models."""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from agora.knowledge.models import Citation
from agora.shared.types import NonEmptyStr, UtcDatetime, utc_now

NonNegativeInt = Annotated[int, Field(ge=0)]


class DebateStatus(StrEnum):
  CREATED = 'created'
  RUNNING = 'running'
  # Persisted while the active task is being cancelled for a moderator
  # pause; startup recovery turns a leftover `pausing` into `paused`.
  PAUSING = 'pausing'
  PAUSED = 'paused'
  STOPPED = 'stopped'
  FINISHED = 'finished'
  FAILED = 'failed'
  # Cut off by an unexpected server termination; set at the next startup.
  INTERRUPTED = 'interrupted'
  # Paused at a round boundary because that round's verification failed:
  # the moderator decides to retry it or to continue without it.
  AWAITING_VERIFICATION = 'awaiting_verification'


class InterventionKind(StrEnum):
  OPENING = 'opening'
  REPLY = 'reply'
  # Rows written by the human moderator (`speaker_id` `moderator`): a
  # message to every party or to one, and a change of the debate topic
  # (`content` is the new topic). They are never a party's turn.
  MODERATOR = 'moderator'
  TOPIC_CHANGE = 'topic_change'


MODERATOR_SPEAKER_ID = 'moderator'
MODERATOR_KINDS: frozenset[InterventionKind] = frozenset(
  {InterventionKind.MODERATOR, InterventionKind.TOPIC_CHANGE}
)


class ModeratorMessageKind(StrEnum):
  QUESTION = 'question'
  CLARIFICATION = 'clarification'
  CHALLENGE = 'challenge'
  INSTRUCTION = 'instruction'


GroundingMode = Literal['simulation', 'documentary']
"""How interventions are grounded. `simulation` means no documentary
verification and no citations. `documentary` retrieves local passages
before every intervention and validates the `[Fn]` markers it cites."""

GROUNDING_MODES: tuple[GroundingMode, ...] = ('simulation', 'documentary')


class EvidenceStatus(StrEnum):
  """Grounding outcome of a documentary intervention.

  `supported`: at least one valid citation. `unsupported`: passages were
  retrieved but none was validly cited. `no_evidence`: nothing was
  retrieved (or retrieval was unavailable) for that turn.
  """

  SUPPORTED = 'supported'
  UNSUPPORTED = 'unsupported'
  NO_EVIDENCE = 'no_evidence'


class DebateConfig(BaseModel):
  """Tunable limits of a debate, validated on construction.

  Unknown keys (such as the retired `max_intervention_tokens`, `rounds`
  and `max_interventions_per_round`) are ignored so older stored
  configurations keep loading; a debate has no round or turn limit, the
  moderator ends rounds (`end_round`) and the debate (`stop`); missing
  ones (such as
  `fact_check_enabled` in configurations stored before Phase 3) take
  their default. `fact_check_enabled` only has an effect in documentary
  mode: simulation rounds are never fact-checked.

  `model` is the debate's LLM model for every speaker and, unless
  `AGORA_FACT_CHECK_MODEL` is set, the fact-checker. `None` (configs
  stored before Phase 4.2) resolves to `AGORA_DEFAULT_MODEL` at run time.
  The model's word range is enforced when a debate is created, not
  here, so stored configurations keep loading.
  """

  model_config = ConfigDict(frozen=True)

  max_words_per_intervention: Annotated[int, Field(ge=20, le=2000)] = 300
  grounding_mode: GroundingMode = 'simulation'
  parallel_openings: bool = True
  # Pause after each party intervention (reason `auto_pause`). Off here so
  # stored configs keep running; new debates default to on at creation.
  pause_after_each_intervention: bool = False
  web_search_enabled: bool = False
  fact_check_enabled: bool = True
  memory_recent_interventions: Annotated[int, Field(ge=1)] = 10
  memory_summary_enabled: bool = True
  max_cost_eur: Annotated[Decimal, Field(gt=0)] = Decimal('1.0')
  model: str | None = None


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
  """A debate between at least two distinct parties.

  `topic` holds the initial question put to the participants. `party_ids`
  is ordered: it is the configured speaking order. `status_reason`
  explains the latest status change when relevant (for example why a
  debate was paused or failed).
  """

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  topic: NonEmptyStr
  party_ids: PartyIds
  config: DebateConfig = DebateConfig()
  status: DebateStatus = DebateStatus.CREATED
  status_reason: str | None = None
  created_at: UtcDatetime = Field(default_factory=utc_now)


class RoundStatus(StrEnum):
  RUNNING = 'running'
  COMPLETED = 'completed'
  CANCELLED = 'cancelled'


class Round(BaseModel):
  """One numbered round of a debate, starting at 1."""

  model_config = ConfigDict(frozen=True)

  debate_id: NonEmptyStr
  number: Annotated[int, Field(ge=1)]
  status: RoundStatus = RoundStatus.RUNNING
  started_at: UtcDatetime = Field(default_factory=utc_now)
  ended_at: UtcDatetime | None = None


class Intervention(BaseModel):
  """A single statement made during a debate.

  `truncated` is true when the generated text was cut at the debate's
  word limit. `event_seq` is the `seq` of the `intervention.completed`
  event that announced it (`None` for older rows or before announcing).
  `evidence_status` is `None` in simulation mode. `citations` holds only
  markers validated against the passages retrieved for that turn;
  `invalid_citation_markers` keeps the others verbatim (e.g. `'[F9]'`).

  Moderator rows (`kind` in `MODERATOR_KINDS`) are never a party's turn:
  `message_kind` (only for `moderator`) says what the moderator asks
  for, `addressed_to` holds the one addressed party (empty: every
  party) and `refers_to_intervention_id` the party intervention a
  clarification or challenge is about. Party rows leave both `None`.
  """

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
  evidence_status: EvidenceStatus | None = None
  invalid_citation_markers: tuple[str, ...] = ()
  truncated: bool = False
  event_seq: NonNegativeInt | None = None
  created_at: UtcDatetime = Field(default_factory=utc_now)
  message_kind: ModeratorMessageKind | None = None
  refers_to_intervention_id: str | None = None

  @property
  def is_party_turn(self) -> bool:
    return self.kind not in MODERATOR_KINDS
