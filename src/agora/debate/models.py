"""Debate domain models."""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
  AfterValidator,
  BaseModel,
  ConfigDict,
  Field,
  StringConstraints,
  model_validator,
)

from agora.knowledge.models import Citation
from agora.search.models import ExternalCitation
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

  Every debate is documentary: each intervention is grounded in local
  passages retrieved before it and its `[Fn]` markers are validated.

  Unknown keys (such as the retired `max_intervention_tokens`, `rounds`,
  `max_interventions_per_round` and `grounding_mode`) are ignored so
  older stored configurations keep loading; a debate has no round or
  turn limit, the moderator ends rounds (`end_round`) and the debate
  (`stop`); missing ones (such as `fact_check_enabled` in configurations
  stored before Phase 3) take their default.

  `model` is the debate's LLM model for every speaker and, unless
  `AGORA_FACT_CHECK_MODEL` is set, the fact-checker. `None` (configs
  stored before Phase 4.2) resolves to `AGORA_DEFAULT_MODEL` at run time.
  The model's word range is enforced when a debate is created, not
  here, so stored configurations keep loading.
  """

  model_config = ConfigDict(frozen=True)

  max_words_per_intervention: Annotated[int, Field(ge=20, le=2000)] = 300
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


TITLE_MAX_LENGTH = 200

Title = Annotated[
  str,
  StringConstraints(
    strip_whitespace=True, min_length=1, max_length=TITLE_MAX_LENGTH
  ),
]


def default_title(created_at: datetime) -> str:
  """`Debate DD/MM/YYYY HH:MM` of the creation time in local time.

  Local time of the machine running Agora (a local, single-user app), so
  the default name matches the moderator's clock.

  Migration 24 derives the same title for debates stored before.
  """
  return f'Debate {created_at.astimezone():%d/%m/%Y %H:%M}'


def with_default_title(data: Any) -> Any:
  """`data` with `default_title` when its title is missing or blank
  (before validation; shared by the debate and its history entry)."""
  if not isinstance(data, dict):
    return data
  title = data.get('title')
  if isinstance(title, str) and title.strip():
    return data
  created = data.get('created_at') or utc_now()
  if isinstance(created, str):
    created = datetime.fromisoformat(created)
  if not isinstance(created, datetime) or created.tzinfo is None:
    return data
  return {**data, 'created_at': created, 'title': default_title(created)}


class Debate(BaseModel):
  """A debate between at least two distinct parties.

  `title` is the moderator's name for it (default: `default_title` of
  `created_at`; renamed at will). `topic` holds the initial question put
  to the participants. `party_ids` is ordered: it is the configured
  speaking order. `status_reason` explains the latest status change when
  relevant (for example why a debate was paused or failed).
  """

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  title: Title = ''
  topic: NonEmptyStr
  party_ids: PartyIds
  config: DebateConfig = DebateConfig()
  status: DebateStatus = DebateStatus.CREATED
  status_reason: str | None = None
  created_at: UtcDatetime = Field(default_factory=utc_now)

  @model_validator(mode='before')
  @classmethod
  def _default_title(cls, data: Any) -> Any:
    return with_default_title(data)


class CitedSource(BaseModel):
  """The metadata a debate's citations snapshotted for one document when
  they were written (migration 25): it outlives the document."""

  model_config = ConfigDict(frozen=True)

  document_id: str
  source_title: str | None
  effective_date: date | None
  publication_date: date | None
  document_version: str | None


class HistorySort(StrEnum):
  CREATED_AT = 'created_at'
  DURATION = 'duration'
  COST = 'cost'


class HistoryQuery(BaseModel):
  """A bounded page of the debate history.

  `search` matches a substring of the title or the topic ignoring case;
  `party_ids` keeps debates where every listed party takes part;
  `created_from` / `created_to` are inclusive days in the machine's
  local time (like `default_title`). Debates without
  a duration (no round yet, or one still open) are listed last in both
  orders.
  """

  model_config = ConfigDict(frozen=True)

  search: str | None = None
  party_ids: tuple[str, ...] = ()
  statuses: tuple[DebateStatus, ...] = ()
  created_from: date | None = None
  created_to: date | None = None
  sort: HistorySort = HistorySort.CREATED_AT
  descending: bool = True
  limit: Annotated[int, Field(ge=1, le=100)] = 20
  offset: NonNegativeInt = 0


class PartyName(BaseModel):
  model_config = ConfigDict(frozen=True)

  id: str
  name: str | None


class DebateSummary(BaseModel):
  """One history entry, aggregated from the persisted records.

  `completed_rounds` counts `completed` rounds; `intervention_count`
  counts party turns (moderator rows excluded); `total_cost_eur` sums
  every cost ledger row of the debate. `duration_seconds` is derived,
  never stored: from the first round's start to the latest round end;
  `None` before any round or while a round is open. `model` is the
  stored config model (`None`: the server default). A blank stored
  `title` reads as `default_title`, like `Debate`.
  """

  model_config = ConfigDict(frozen=True)

  id: str
  title: str
  topic: str
  parties: tuple[PartyName, ...]
  created_at: UtcDatetime
  status: DebateStatus
  status_reason: str | None
  completed_rounds: NonNegativeInt
  intervention_count: NonNegativeInt
  total_cost_eur: Decimal
  duration_seconds: NonNegativeInt | None
  model: str | None

  @model_validator(mode='before')
  @classmethod
  def _default_title(cls, data: Any) -> Any:
    return with_default_title(data)


class HistoryPage(BaseModel):
  model_config = ConfigDict(frozen=True)

  items: tuple[DebateSummary, ...]
  total: NonNegativeInt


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
  `evidence_status` is `None` for moderator rows. `citations` holds only
  markers validated against the passages retrieved for that turn;
  `invalid_citation_markers` keeps the others verbatim (e.g. `'[F9]'`).
  `external_citations` (web search debates only) holds the external
  sources the turn validly cited (`[W1]`..), kept apart from the local
  `citations`; an unknown `[Wn]` is an invalid marker like `[F9]`.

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
  external_citations: tuple[ExternalCitation, ...] = ()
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
