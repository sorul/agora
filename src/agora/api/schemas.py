"""HTTP/WebSocket schemas, kept apart from the domain models.

Money is always a decimal string in euros; datetimes are ISO 8601.
"""

import re
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
  AfterValidator,
  BaseModel,
  ConfigDict,
  Field,
  StringConstraints,
)

from agora.billing.models import (
  AccountingStatus,
  CostBreakdown,
  format_eur,
)
from agora.debate.budget import BudgetChange
from agora.debate.challenges import Challenge
from agora.debate.models import (
  TITLE_MAX_LENGTH,
  Debate,
  DebateConfig,
  DebateSummary,
  Intervention,
  Round,
)
from agora.debate.questions import DirectedQuestion
from agora.debate.repetition import RepetitionFlag
from agora.knowledge.ingestion import IngestionAction
from agora.knowledge.metadata import source_versions
from agora.knowledge.models import (
  Chunk,
  Citation,
  Document,
  DocumentStatus,
)
from agora.observability.trace import TraceEvent
from agora.personas.models import Participant
from agora.settings_store.service import SettingEntry
from agora.verification.models import (
  InterventionCorrection,
  RoundVerification,
  VerificationAttempt,
  VerifiedClaim,
)
from agora.verification.report import round_report


def _optional_eur(amount: Decimal | None) -> str | None:
  return None if amount is None else format_eur(amount)


class _Out(BaseModel):
  model_config = ConfigDict(frozen=True)


class SpokespersonOut(_Out):
  id: str
  display_name: str
  communication_style: str
  rhetorical_traits: list[str]


NEUTRAL_PARTY_COLOR = '#6B7280'
"""Shown for parties stored before colors existed."""


class PartyOut(_Out):
  """A party and its spokesperson. `acronym` is the `@` mention handle;
  `color` is application-defined `#RRGGBB` (not official branding)."""

  id: str
  name: str
  acronym: str
  color: str
  description: str
  is_fictional: bool
  spokesperson: SpokespersonOut

  @classmethod
  def of(cls, participant: Participant) -> 'PartyOut':
    party, spokesperson = participant.party, participant.spokesperson
    return cls(
      id=party.id,
      name=party.name,
      acronym=party.acronym,
      color=party.color or NEUTRAL_PARTY_COLOR,
      description=party.description,
      is_fictional=party.is_fictional,
      spokesperson=SpokespersonOut(
        id=spokesperson.id,
        display_name=spokesperson.display_name,
        communication_style=spokesperson.communication_style,
        rhetorical_traits=list(spokesperson.rhetorical_traits),
      ),
    )


class DebateConfigOut(_Out):
  max_words_per_intervention: int
  max_cost_eur: str
  web_search_enabled: bool
  memory_recent_interventions: int
  fact_check_enabled: bool = True
  model: str | None = None
  # Additive (Phase 6): summaries of turns older than the recent window.
  memory_summary_enabled: bool = True
  # Phase 5 (additive): round-1 openings stream at once.
  parallel_openings: bool = True
  # Additive: pause after every party intervention.
  pause_after_each_intervention: bool = False

  @classmethod
  def of(cls, config: DebateConfig) -> 'DebateConfigOut':
    return cls(
      max_words_per_intervention=config.max_words_per_intervention,
      max_cost_eur=format_eur(config.max_cost_eur),
      web_search_enabled=config.web_search_enabled,
      fact_check_enabled=config.fact_check_enabled,
      memory_recent_interventions=config.memory_recent_interventions,
      memory_summary_enabled=config.memory_summary_enabled,
      model=config.model,
      parallel_openings=config.parallel_openings,
      pause_after_each_intervention=config.pause_after_each_intervention,
    )


class DebateDefaultsOut(DebateConfigOut):
  """Defaults plus the server cap on any budget (`max_budget_cap_eur`,
  the highest `set_budget` amount accepted; `None` when not given)."""

  max_budget_cap_eur: str | None = None
  # Phase 6: whether a search provider is configured, so a new debate
  # may set `web_search_enabled`.
  web_search_available: bool = False

  @classmethod
  def of(
    cls,
    config: DebateConfig,
    *,
    max_budget_cap_eur: Decimal | None = None,
    web_search_available: bool = False,
  ) -> 'DebateDefaultsOut':
    return cls(
      **DebateConfigOut.of(config).model_dump(),
      max_budget_cap_eur=_optional_eur(max_budget_cap_eur),
      web_search_available=web_search_available,
    )


class DebateConfigIn(BaseModel):
  """Optional overrides; omitted fields keep the `DebateConfig` default.

  Limits are validated by `DebateConfig` itself so they are defined once.
  """

  model_config = ConfigDict(extra='forbid')

  max_words_per_intervention: int | None = None
  max_cost_eur: Decimal | None = None
  web_search_enabled: bool | None = None
  memory_recent_interventions: int | None = None
  fact_check_enabled: bool | None = None
  model: str | None = None
  parallel_openings: bool | None = None
  pause_after_each_intervention: bool | None = None
  memory_summary_enabled: bool | None = None

  def overrides(self) -> dict[str, Any]:
    return self.model_dump(exclude_none=True)


def _unique(values: list[str]) -> list[str]:
  if len(set(values)) != len(values):
    raise ValueError('party_ids must be unique')
  return values


class ModelOut(_Out):
  """A model a new debate may choose (`GET /api/models`).

  Prices are EUR per 1k tokens as decimal strings, `None` when unknown.
  """

  id: str
  label: str
  reasoning: bool
  min_words: int
  max_words: int
  default_words: int
  price_in_eur_per_1k: str | None
  price_out_eur_per_1k: str | None
  default: bool


class DebateCreateIn(BaseModel):
  model_config = ConfigDict(extra='forbid')

  question: Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
  ]
  party_ids: Annotated[
    list[Annotated[str, StringConstraints(min_length=1)]],
    Field(min_length=2),
    AfterValidator(_unique),
  ]
  config: DebateConfigIn = Field(default_factory=DebateConfigIn)


class DebateOut(_Out):
  """`status`: `created`, `running`, `paused`, `stopped`, `finished`,
  `failed`, `interrupted` or `awaiting_verification` (a round's
  verification failed; the moderator retries it or continues without
  it, see the WebSocket controls). `title` defaults to `Debate
  DD/MM/YYYY HH:MM` of the UTC creation time and is renamed with
  `PATCH /api/debates/{id}`."""

  id: str
  title: str
  question: str
  party_ids: list[str]
  status: str
  status_reason: str | None
  created_at: datetime
  config: DebateConfigOut

  @classmethod
  def of(cls, debate: Debate) -> 'DebateOut':
    return cls(
      id=debate.id,
      title=debate.title,
      question=debate.topic,
      party_ids=list(debate.party_ids),
      status=debate.status.value,
      status_reason=debate.status_reason,
      created_at=debate.created_at,
      config=DebateConfigOut.of(debate.config),
    )


TITLE_EMPTY = 'El título no puede estar vacío.'
TITLE_TOO_LONG = (
  f'El título no puede superar los {TITLE_MAX_LENGTH} caracteres.'
)


def _title(value: str) -> str:
  value = value.strip()
  if not value:
    raise ValueError(TITLE_EMPTY)
  if len(value) > TITLE_MAX_LENGTH:
    raise ValueError(TITLE_TOO_LONG)
  return value


class DebateRenameIn(BaseModel):
  model_config = ConfigDict(extra='forbid')

  title: Annotated[str, AfterValidator(_title)]


class HistoryPartyOut(_Out):
  """`name` is `None` for a party no longer in the catalog."""

  id: str
  name: str | None


class DebateHistoryEntryOut(_Out):
  """One debate of the history (see `DebateSummary`): `model` is
  resolved (the server default when the debate stored none) and
  `duration_seconds` is derived from the round timestamps."""

  id: str
  title: str
  question: str
  party_ids: list[str]
  parties: list[HistoryPartyOut]
  created_at: datetime
  status: str
  status_reason: str | None
  completed_rounds: int
  intervention_count: int
  total_cost_eur: str
  duration_seconds: int | None
  model: str

  @classmethod
  def of(
    cls, summary: DebateSummary, *, default_model: str
  ) -> 'DebateHistoryEntryOut':
    return cls(
      id=summary.id,
      title=summary.title,
      question=summary.topic,
      party_ids=[p.id for p in summary.parties],
      parties=[HistoryPartyOut(id=p.id, name=p.name) for p in summary.parties],
      created_at=summary.created_at,
      status=summary.status.value,
      status_reason=summary.status_reason,
      completed_rounds=summary.completed_rounds,
      intervention_count=summary.intervention_count,
      total_cost_eur=format_eur(summary.total_cost_eur),
      duration_seconds=summary.duration_seconds,
      model=summary.model or default_model,
    )


class DebateHistoryOut(_Out):
  """A page of `GET /api/debates`; `total` counts every match."""

  items: list[DebateHistoryEntryOut]
  total: int
  limit: int
  offset: int


class RoundOut(_Out):
  number: int
  status: str
  started_at: datetime
  ended_at: datetime | None

  @classmethod
  def of(cls, round_: Round) -> 'RoundOut':
    return cls(
      number=round_.number,
      status=round_.status.value,
      started_at=round_.started_at,
      ended_at=round_.ended_at,
    )


class CitationOut(_Out):
  """A validated reference from an intervention to a local passage.

  `marker` is the `F<n>` the turn used for it in `content`; `None` for
  citations stored before migration 30 (`citation_markers` infers it
  from the content, as the exports and the frontend do)."""

  document_id: str
  chunk_id: str
  filename: str
  page: int | None
  section: str | None
  excerpt: str
  marker: str | None = None

  @classmethod
  def of(cls, citation: Citation) -> 'CitationOut':
    return cls.model_validate(citation.model_dump(mode='json'))


_MARKER_GROUP = re.compile(r'\[\s*([FW]\d+(?:\s*[,;]\s*[FW]\d+)*)\s*\]')
_LOCAL_MARKER = re.compile(r'F(\d+)')


def citation_markers(
  content: str, count: int, invalid: Iterable[str] = ()
) -> list[str | None]:
  """The markers of `count` citations stored without one, as the
  citation validation assigned them: the distinct valid `[Fn]` markers
  of `content` in order of first appearance (`F03` is `F3`; markers in
  `invalid`, such as `[F9]`, matched no passage). `None` past the
  markers found."""
  rejected = set(invalid)
  found: list[str] = []
  for group in _MARKER_GROUP.finditer(content):
    for number in _LOCAL_MARKER.findall(group.group(1)):
      marker = f'F{int(number)}'
      if f'[{marker}]' not in rejected and marker not in found:
        found.append(marker)
  return [*found[:count], *([None] * max(0, count - len(found)))]


class ExternalCitationOut(_Out):
  """An external web source an intervention cited (`marker` `W1`.., per
  turn) or a verdict used: always `origin` `external`, never a local
  document. `retrieved_at` is when Agora retrieved it; `published_date`
  is `None` when the provider did not give it (never invented);
  `excerpt` is the provider's sanitized snippet (untrusted, never
  sufficient proof by itself); `source_kind` one of `primary_source`,
  `official_statistics`, `legislation`, `party_publication`,
  `journalism`, `opinion`, `unknown`."""

  marker: str
  source_id: str
  url: str
  title: str | None
  publisher: str
  published_date: date | None
  retrieved_at: datetime
  excerpt: str
  source_kind: str
  origin: Literal['external'] = 'external'


class InterventionCorrectionOut(_Out):
  """A contradicted claim the intervention explicitly corrects
  (`kind` `corrected`) or acknowledges (`acknowledged`) in natural
  language; `claim_id` / `ref` identify the original finding."""

  claim_id: str
  ref: str
  kind: str

  @classmethod
  def of(
    cls, correction: InterventionCorrection
  ) -> 'InterventionCorrectionOut':
    return cls(
      claim_id=correction.claim_id,
      ref=correction.ref,
      kind=correction.kind.value,
    )


class InterventionOut(_Out):
  """Same fields as the `intervention.completed` event payload, plus
  `event_seq`: the `seq` of that event (the envelope's `seq`), `None` for
  older rows or an intervention not announced yet, and `corrections`.

  `corrections` lists the contradicted claims this intervention
  explicitly corrects or acknowledges (resolved right after the
  `intervention.completed` event, announced live as `claim.resolved`);
  `content` never contains the internal markers. Interventions stored
  before markers were filtered have none and may still show the markers
  in `content`.

  `citations` each carry the `marker` (`F<n>`) the turn used (`None`
  for historical rows, see `CitationOut`).

  `evidence_status` is `None` for moderator rows, else `supported`,
  `unsupported` or `no_evidence`; `invalid_citation_markers` lists cited
  markers that matched no passage retrieved for that turn.
  `external_citations` (web search debates) lists the external sources
  the turn cited with a `[Wn]` provided in that turn (`origin`
  `external`), apart from the local `citations`; an unknown `[Wn]` is an
  invalid marker.

  Moderator rows share the shape: `speaker_id` `moderator`, `kind`
  `moderator` (a message; `message_kind` `question`, `clarification`,
  `challenge` or `instruction`, `addressed_to` the one addressed party or
  empty for every party, `refers_to_intervention_id` the party
  intervention it is about, if any) or `topic_change` (`content` is the
  new topic). Both are `None` for party turns and older rows."""

  id: str
  debate_id: str
  round_number: int
  sequence: int
  speaker_id: str
  kind: str
  content: str
  addressed_to: list[str]
  citations: list[CitationOut]
  external_citations: list[ExternalCitationOut] = Field(default_factory=list)
  evidence_status: str | None = None
  invalid_citation_markers: list[str] = Field(default_factory=list)
  created_at: datetime
  truncated: bool = False
  event_seq: int | None = None
  message_kind: str | None = None
  refers_to_intervention_id: str | None = None
  corrections: list[InterventionCorrectionOut] = Field(default_factory=list)
  repetition_flags: list['RepetitionFlagOut'] = Field(default_factory=list)

  @classmethod
  def of(
    cls,
    intervention: Intervention,
    corrections: Iterable[InterventionCorrection] = (),
    flags: Iterable[RepetitionFlag] = (),
  ) -> 'InterventionOut':
    return cls.model_validate(
      {
        **intervention.model_dump(mode='json'),
        'corrections': [InterventionCorrectionOut.of(c) for c in corrections],
        'repetition_flags': [RepetitionFlagOut.of(f) for f in flags],
      }
    )


class RepetitionFlagOut(_Out):
  """A repetition flag of a party turn (see `agora.debate.repetition`):
  same fields as the `intervention.flagged` event payload. Diagnostic
  only: the turn's text never changes."""

  id: int | None
  kind: Literal[
    'exact', 'near_duplicate', 'circular_exchange', 'repeated_challenge'
  ]
  speaker_id: str
  compared_intervention_id: str | None
  counterpart_id: str | None
  challenge_id: int | None
  after_topic_change: bool
  ngram_score: float | None
  embedding_score: float | None
  reason: str
  created_at: datetime

  @classmethod
  def of(cls, flag: RepetitionFlag) -> 'RepetitionFlagOut':
    return cls.model_validate(
      flag.model_dump(exclude={'debate_id', 'intervention_id'})
    )


class CostsOut(_Out):
  """Totals include every ledger status; `actual_eur` is the confirmed
  part and `estimated_eur` the estimated one (estimated, incomplete and
  pending calls). `has_incomplete` flags interrupted calls.

  `committed_eur` is what the server counts against the limit: the
  ledger total or, while a run is live, its guard's spent plus reserved
  when higher (the lower bound `set_budget` accepts); `remaining_eur` is
  `max_cost_eur - committed_eur`, never negative. `max_budget_cap_eur`
  is the server cap on any budget (`None` when not given)."""

  total_eur: str
  by_agent: dict[str, str]
  max_cost_eur: str
  remaining_eur: str
  actual_eur: str = '0'
  estimated_eur: str = '0'
  has_incomplete: bool = False
  committed_eur: str = '0'
  max_budget_cap_eur: str | None = None

  @classmethod
  def of(
    cls,
    by_agent: dict[str, Decimal],
    max_cost_eur: Decimal,
    by_status: dict[AccountingStatus, Decimal] | None = None,
    *,
    live_committed_eur: Decimal | None = None,
    max_budget_cap_eur: Decimal | None = None,
  ) -> 'CostsOut':
    total = sum(by_agent.values(), Decimal('0'))
    committed = (
      total if live_committed_eur is None else max(total, live_committed_eur)
    )
    breakdown = CostBreakdown.of(by_status or {})
    return cls(
      total_eur=format_eur(total),
      by_agent={k: format_eur(v) for k, v in by_agent.items()},
      max_cost_eur=format_eur(max_cost_eur),
      remaining_eur=format_eur(max(max_cost_eur - committed, Decimal('0'))),
      committed_eur=format_eur(committed),
      max_budget_cap_eur=_optional_eur(max_budget_cap_eur),
      actual_eur=format_eur(breakdown.actual_eur),
      estimated_eur=format_eur(breakdown.estimated_eur),
      has_incomplete=breakdown.has_incomplete,
    )


class VerificationEvidenceOut(_Out):
  """A corpus passage a verdict relies on. `relation` is `supports`,
  `contradicts` or `context`; `marker` (`E1`..) is per claim.
  `publication_date` / `document_version` snapshot the document's
  metadata at verification time (`None` when unknown or verified before
  they existed)."""

  marker: str
  document_id: str
  chunk_id: str
  filename: str
  party_id: str | None
  excerpt: str
  relation: str
  publication_date: date | None = None
  document_version: str | None = None
  origin: Literal['local'] = 'local'


class VerificationExternalEvidenceOut(ExternalCitationOut):
  """An external source a verdict relies on (web search debates):
  `marker` `W1`.. per claim, `relation` like local evidence."""

  relation: str


class VerificationFindingOut(_Out):
  """An extracted claim and its verdict.

  `kind`: `factual`, `party_position`, `prediction`, `opinion` or
  `rhetorical`. `status`: `supported`, `contradicted`,
  `insufficient_evidence`, `not_verifiable`, or `None` when the verifier
  returned no verdict (then `explanation`, `uncertainty` and
  `verified_at` are `None` too). `uncertainty`: `low`, `medium`, `high`.
  `flags` lists deterministic temporal review flags: `temporal_conflict`
  (supporting and contradicting evidence from different versions or
  dates of one source or party: never resolved, `insufficient_evidence`),
  `undated_source` (rests only on undated documents) and
  `multiple_versions` (rests on a source with other versions) and, in
  web search debates, `external_only` (rests only on external search
  results: uncertainty at least `medium`). `evidence` holds local
  passages (`origin` `local`); `external_evidence` the external sources
  the fact-checker found itself (`origin` `external`, with URL,
  publisher, publication date and retrieval time).

  `ref` is the claim's short reference (`V-` + at least 6 hex, unique in
  the debate) shown to the speakers. `resolution` (`open`,
  `acknowledged`, `corrected`) is what the responsible speaker did about
  a `contradicted` claim, set only by an explicit entry (`reconoce` /
  `rectifica`) in the trailing correction metadata block of a later
  intervention of theirs (`resolved_by_intervention_id`, `resolved_at`;
  see `orchestration.correction_stream`); historical rows may have been
  resolved by the legacy inline markers. Any other verdict stays `open`.
  The debate's pending contradictions are derived from these findings:
  `status == 'contradicted'` and `resolution != 'corrected'` in rounds
  whose verification is `completed`.
  """

  claim_id: str
  ref: str
  round_number: int
  intervention_id: str
  speaker_id: str
  party_id: str | None
  target_party_id: str | None
  kind: str
  quote: str
  text: str
  status: str | None
  explanation: str | None
  uncertainty: str | None
  flags: list[str] = Field(default_factory=list)
  from_cache: bool
  verified_at: datetime | None
  evidence: list[VerificationEvidenceOut]
  external_evidence: list[VerificationExternalEvidenceOut] = Field(
    default_factory=list
  )
  resolution: str = 'open'
  resolved_by_intervention_id: str | None = None
  resolved_at: datetime | None = None


class VerificationAttemptOut(_Out):
  """One run of a round verification. `cost_eur` (decimal string) is that
  attempt's spend alone; `None` while running or after a crash."""

  attempt: int
  status: str
  error: str | None
  cost_eur: str | None
  started_at: datetime
  completed_at: datetime | None


class RoundVerificationOut(_Out):
  """Fact-check state of one round; same shape as the `round.verified`
  event payload.

  `status`: `pending`, `completed`, `failed`, `paused`, `cancelled`,
  `not_applicable` (fact-checking disabled: never
  checked) or `skipped` (failed, then the moderator continued without
  it: never verified). `error` is a code such as
  `invalid_output: fact_check`, `truncated_output: claim_extraction` (the
  reply was cut for lack of room even after one larger retry),
  `llm_error: …`, `external_source_disabled`, `internal_error`,
  `timeout`, `budget` or `interrupted`. `cost_eur`
  (decimal string) sums the ledger rows of agent `fact_checker` with
  purposes `claim_extraction` and `fact_check` for that round over every
  attempt; `None` when not applicable. `attempt` is the latest attempt
  number and `attempts` the history, oldest first (empty for rounds
  verified before Phase 3.1 and for `not_applicable` rounds)."""

  round_number: int
  status: str
  attempt: int = 1
  model: str | None
  error: str | None
  claim_count: int
  cost_eur: str | None
  started_at: datetime
  completed_at: datetime | None
  findings: list[VerificationFindingOut]
  attempts: list[VerificationAttemptOut] = Field(default_factory=list)

  @classmethod
  def of(
    cls,
    verification: RoundVerification,
    claims: Sequence[VerifiedClaim],
    attempts: Sequence[VerificationAttempt] = (),
  ) -> 'RoundVerificationOut':
    return cls.model_validate(round_report(verification, claims, attempts))


class BudgetChangeOut(_Out):
  """One accepted `set_budget`: amounts as decimal strings;
  `committed_eur` is what was committed when it was applied."""

  previous_eur: str
  new_eur: str
  committed_eur: str
  command_id: str | None
  created_at: datetime

  @classmethod
  def of(cls, change: BudgetChange) -> 'BudgetChangeOut':
    return cls(
      previous_eur=format_eur(change.previous_eur),
      new_eur=format_eur(change.new_eur),
      committed_eur=format_eur(change.committed_eur),
      command_id=change.command_id,
      created_at=change.created_at,
    )


class DirectedQuestionOut(_Out):
  """One directed moderator question (see `agora.debate.questions`):
  `status` `pending` | `answered` | `cancelled` | `unanswerable`;
  `response_intervention_id` is the answering turn; `reason`
  `debate_stopped` | `debate_failed` | `no_turns_left` for the terminal
  outcomes. Same fields as the `question.updated` event payload."""

  id: int
  moderator_intervention_id: str
  target_party: str
  status: Literal['pending', 'answered', 'cancelled', 'unanswerable']
  response_intervention_id: str | None
  reason: str | None
  created_at: datetime
  resolved_at: datetime | None

  @classmethod
  def of(cls, question: DirectedQuestion) -> 'DirectedQuestionOut':
    if question.id is None:
      raise ValueError('a stored directed question has an id')
    return cls(
      id=question.id,
      moderator_intervention_id=question.moderator_intervention_id,
      target_party=question.target_party,
      status=question.status.value,
      response_intervention_id=question.response_intervention_id,
      reason=question.reason,
      created_at=question.created_at,
      resolved_at=question.resolved_at,
    )


class ChallengeOut(_Out):
  """One direct challenge between parties (see
  `agora.debate.challenges`). Same fields as the `challenge.created` /
  `challenge.resolved` event payloads."""

  id: int
  debate_id: str
  source_intervention_id: str
  source_agent_id: str
  target_agent_id: str
  target_intervention_id: str | None
  kind: Literal['challenge', 'question', 'clarification', 'reply_request']
  status: Literal['pending', 'answered', 'expired', 'dropped']
  round_number: int
  resolved_by_intervention_id: str | None
  resolved_round: int | None
  reason: str | None
  created_at: datetime
  resolved_at: datetime | None

  @classmethod
  def of(cls, challenge: Challenge) -> 'ChallengeOut':
    if challenge.id is None:
      raise ValueError('a stored challenge has an id')
    return cls(
      id=challenge.id,
      debate_id=challenge.debate_id,
      source_intervention_id=challenge.source_intervention_id,
      source_agent_id=challenge.source_agent_id,
      target_agent_id=challenge.target_agent_id,
      target_intervention_id=challenge.target_intervention_id,
      kind=challenge.kind,
      status=challenge.status.value,
      round_number=challenge.round_number,
      resolved_by_intervention_id=challenge.resolved_by_intervention_id,
      resolved_round=challenge.resolved_round,
      reason=challenge.reason,
      created_at=challenge.created_at,
      resolved_at=challenge.resolved_at,
    )


class DebateDetailOut(_Out):
  """`verifications` lists one entry per fact-checked round (empty for
  debates from before Phase 3 or not started yet). `interventions` holds
  party turns and moderator rows (messages, topic changes) in sequence
  order; `current_topic` is the latest topic change, else the initial
  question (`debate.question`). `costs.max_cost_eur` is the current limit
  (after any `set_budget`) and `costs.total_eur` the committed spend;
  `budget_changes` lists the moderator's budget changes, oldest first.
  `directed_questions` lists the directed moderator questions, oldest
  first, with their status (updated live by `question.updated`).
  A round verification waiting for the moderator carries its `error`
  (`budget` when the budget refused it) and `attempts`."""

  debate: DebateOut
  participants: list[PartyOut]
  rounds: list[RoundOut]
  interventions: list[InterventionOut]
  costs: CostsOut
  verifications: list[RoundVerificationOut] = Field(default_factory=list)
  current_topic: str | None = None
  budget_changes: list[BudgetChangeOut] = Field(default_factory=list)
  directed_questions: list[DirectedQuestionOut] = Field(default_factory=list)


class DocumentVersionOut(_Out):
  """Another version of the same source."""

  document_id: str
  filename: str
  publication_date: date | None
  document_version: str | None


class DocumentOut(_Out):
  """A stored document. `stale` documents were indexed with another
  embedding model and are not searchable until reindexed.

  Temporal metadata is optional and `None` when unknown (never inferred):
  `publication_date` and `effective_date` (`YYYY-MM-DD`),
  `document_version`, `source_title` and `metadata_updated_at` (last
  metadata edit). `source_key` is the case-folded title; documents of the
  same party sharing it are versions of one source, listed in `versions`
  (the others, dated oldest first, undated last; never by upload time).
  `version_ambiguity` flags such a group for review when some version
  has no publication date or two share a date with different labels."""

  id: str
  filename: str
  party_id: str | None
  source_type: str
  format: str
  status: str
  stale: bool
  error_code: str | None
  error_message: str | None
  page_count: int | None
  chunk_count: int
  embedding_space: str | None
  ingested_at: datetime
  updated_at: datetime
  publication_date: date | None = None
  effective_date: date | None = None
  document_version: str | None = None
  source_title: str | None = None
  metadata_updated_at: datetime | None = None
  source_key: str | None = None
  versions: list[DocumentVersionOut] = Field(default_factory=list)
  version_ambiguity: bool = False
  origin: Literal['upload', 'web'] = 'upload'
  origin_url: str | None = None

  @classmethod
  def of(
    cls, document: Document, corpus: Sequence[Document] = ()
  ) -> 'DocumentOut':
    """`corpus` holds the stored documents used to find other versions."""
    group = source_versions(document, corpus)
    return cls(
      id=document.id,
      filename=document.filename,
      party_id=document.party_id,
      source_type=document.source_type,
      format=document.format.value,
      status=document.status.value,
      stale=document.status is DocumentStatus.STALE,
      error_code=(
        None if document.error_code is None else document.error_code.value
      ),
      error_message=document.error_message,
      page_count=document.page_count,
      chunk_count=document.chunk_count,
      embedding_space=document.embedding_space,
      ingested_at=document.ingested_at,
      updated_at=document.updated_at,
      publication_date=document.publication_date,
      effective_date=document.effective_date,
      document_version=document.document_version,
      source_title=document.source_title,
      metadata_updated_at=document.metadata_updated_at,
      source_key=document.source_key,
      versions=[
        DocumentVersionOut(
          document_id=v.document_id,
          filename=v.filename,
          publication_date=v.publication_date,
          document_version=v.document_version,
        )
        for v in group.versions
      ],
      version_ambiguity=group.ambiguous,
      origin=document.origin,
      origin_url=document.origin_url,
    )


class DocumentMetadataIn(BaseModel):
  """`PATCH /api/documents/{id}/metadata` body: only the fields sent
  change; an explicit `null` (or blank) clears one. Values are validated
  by the route so errors carry Spanish messages."""

  model_config = ConfigDict(extra='forbid')

  publication_date: Any = None
  effective_date: Any = None
  document_version: Any = None
  source_title: Any = None


class DocumentIngestOut(_Out):
  """`action` is `created`, `updated`, `unchanged` or `failed` (the
  failure is persisted on the document with its code and message)."""

  action: IngestionAction
  document: DocumentOut


class ExternalSourceOut(_Out):
  """An external source stored with a debate (`external_sources`), apart
  from the local corpus. `published_date` is `None` when unknown (never
  invented); `excerpt` is the sanitized provider snippet (untrusted).
  `promoted` says whether the user added it to the local corpus;
  `document_id` is that local document. `retrieved_by` lists the agents
  whose searches returned it (party ids, or `fact_checker`) and
  `cited_by` the parties citing it in an intervention, each once in
  order."""

  source_id: str
  url: str
  title: str | None
  publisher: str
  published_date: date | None
  retrieved_at: datetime
  excerpt: str
  source_kind: str
  promoted: bool = False
  document_id: str | None = None
  retrieved_by: list[str] = []
  cited_by: list[str] = []


class ExternalSourcePromoteIn(BaseModel):
  """`POST .../external-sources/{id}/promote` body. `confirm` must be
  `true` (the user's explicit decision); `party_id` optionally assigns
  the new document to an active party."""

  model_config = ConfigDict(extra='forbid')

  confirm: bool = False
  party_id: str | None = None


class ChunkOut(_Out):
  """The passage behind a citation, as stored in the local index."""

  document_id: str
  chunk_id: str
  filename: str
  index: int
  page: int | None
  section: str | None
  text: str

  @classmethod
  def of(cls, chunk: Chunk, filename: str) -> 'ChunkOut':
    return cls(
      document_id=chunk.document_id,
      chunk_id=chunk.chunk_id,
      filename=filename,
      index=chunk.index,
      page=chunk.page,
      section=chunk.section,
      text=chunk.text,
    )


# Longest `reason` / `detail` / `note` a diagnostics entry carries.
_DIAGNOSTIC_TEXT_CHARS = 200


def _text(payload: Any, key: str) -> str | None:
  value = payload.get(key)
  if not isinstance(value, str) or not value:
    return None
  return value[:_DIAGNOSTIC_TEXT_CHARS]


def _strings(value: Any) -> list[str]:
  if not isinstance(value, list):
    return []
  return [v for v in value if isinstance(v, str)]


class AgentUsageOut(_Out):
  """LLM usage of one agent and purpose (see `UsageStats`); `cost_eur`
  is a decimal string, as in `costs`."""

  agent_id: str
  purpose: str
  system_agent: bool
  calls: int
  incomplete_calls: int
  prompt_tokens: int
  completion_tokens: int
  cost_eur: str
  avg_latency_ms: float | None


class PurposeUsageOut(_Out):
  """LLM usage of one purpose over every agent (`total`: every purpose)."""

  purpose: str
  calls: int
  prompt_tokens: int
  completion_tokens: int
  cost_eur: str


class CacheCountersOut(_Out):
  retrieval_searches: int
  retrieval_cache_hits: int
  verification_attempts: int
  verification_cache_hits: int
  extraction_cache_hits: int


class CoordinatorDecisionOut(_Out):
  """One coordinator turn decision from the trace: the selected party,
  the reason and rule, eligible and deferred candidates, ambiguity
  signals, whether the coordinator model was called / used and why its
  choice was not used (`fallback_reason`), and the published
  `selection_note`. Never prompts or model output."""

  id: int
  ts: datetime
  round_number: int | None
  sequence: int | None
  selected: str | None
  reason: str | None
  rule: str | None
  eligible: list[str]
  deferred: list[str]
  ambiguity_signals: list[str]
  llm_called: bool
  llm_used: bool
  fallback_reason: str | None
  note: str | None

  @classmethod
  def of(cls, event: TraceEvent) -> 'CoordinatorDecisionOut':
    payload = event.payload
    ambiguity = payload.get('ambiguity')
    sequence = payload.get('sequence')
    return cls(
      id=event.id or 0,
      ts=event.ts,
      round_number=event.round_number,
      sequence=sequence if type(sequence) is int else None,
      selected=event.agent_id,
      reason=_text(payload, 'reason'),
      rule=_text(payload, 'rule'),
      eligible=_strings(payload.get('eligible')),
      deferred=_strings(payload.get('deferred')),
      ambiguity_signals=_strings(ambiguity.get('signals'))
      if isinstance(ambiguity, dict)
      else [],
      llm_called=payload.get('llm_called') is True,
      llm_used=payload.get('llm_used') is True,
      fallback_reason=_text(payload, 'fallback_reason'),
      note=_text(payload, 'note'),
    )


DiagnosticWarningKind = Literal[
  'repetition',
  'challenge_expired',
  'challenge_dropped',
  'challenge_invalid_target',
  'coordinator_fallback',
  'budget_paused',
  'execution_failed',
  'openings_fallback',
  'memory_rejected',
  'verification_failed',
  'other',
]


class DiagnosticWarningOut(_Out):
  """One trace event worth the moderator's attention (see
  `SqliteTraceRepository.list_warnings`). `reason` is a machine reason
  or a short deterministic explanation; `detail` a sub-kind (repetition
  or challenge kind, error type). Never transcript or prompt text."""

  id: int
  ts: datetime
  kind: DiagnosticWarningKind
  round_number: int | None
  intervention_id: str | None
  agent_id: str | None
  reason: str | None
  detail: str | None

  @classmethod
  def of(cls, event: TraceEvent) -> 'DiagnosticWarningOut':
    payload = event.payload
    kind, reason, detail = _warning(event.kind, payload)
    return cls(
      id=event.id or 0,
      ts=event.ts,
      kind=kind,
      round_number=event.round_number,
      intervention_id=event.intervention_id,
      agent_id=event.agent_id,
      reason=reason,
      detail=detail,
    )


def _warning(
  kind: str, payload: Any
) -> tuple[DiagnosticWarningKind, str | None, str | None]:
  reason = _text(payload, 'reason')
  if kind == 'repetition':
    return 'repetition', reason, _text(payload, 'kind')
  if kind == 'challenge':
    event = payload.get('event')
    detail = _text(payload, 'kind') or _text(payload, 'acronym')
    if event == 'expired':
      return 'challenge_expired', reason, detail
    if event == 'dropped':
      return 'challenge_dropped', reason, detail
    return 'challenge_invalid_target', reason, detail
  if kind == 'speaker_selected':
    return 'coordinator_fallback', _text(payload, 'fallback_reason'), None
  if kind == 'budget_paused':
    return 'budget_paused', reason, None
  if kind == 'execution_failed':
    return (
      'execution_failed',
      reason or _text(payload, 'stage'),
      _text(payload, 'error_type'),
    )
  if kind == 'openings_batch':
    return 'openings_fallback', reason, None
  if kind == 'memory_updated':
    return 'memory_rejected', reason, None
  if kind == 'verification':
    return 'verification_failed', _text(payload, 'error'), None
  return 'other', reason, None


class DebateDiagnosticsOut(_Out):
  """Moderator diagnostics of one debate (`GET …/diagnostics`): LLM
  usage per agent and purpose, totals per purpose and overall, cache
  counters, and the latest `limit` coordinator decisions and warnings
  (oldest first)."""

  debate_id: str
  usage: list[AgentUsageOut]
  by_purpose: list[PurposeUsageOut]
  total: PurposeUsageOut
  caches: CacheCountersOut
  decisions: list[CoordinatorDecisionOut]
  warnings: list[DiagnosticWarningOut]
  limit: int


class SettingEntryOut(_Out):
  """One overridable setting (`GET /api/settings`).

  `source`: `env` (an explicit environment or `.env` value; read-only,
  `locked_by_env`), `override` (stored from the UI) or `default`.
  `value` is the configured value; for `requires_restart` entries
  `pending_restart` says it differs from the one the running
  application uses. `type`: `boolean`, `integer`, `number`, `decimal`
  (a string), `choice`, `model` or `string`; `nullable` ones accept
  `null` (use the documented fallback). Bounds are inclusive
  (`minimum`/`maximum`) or exclusive (`exclusive_*`), `None` when
  unbounded.
  """

  key: str
  group: str
  section: str
  label: str
  description: str
  type: str
  nullable: bool
  value: Any
  default: Any
  source: str
  locked_by_env: bool
  requires_restart: bool
  pending_restart: bool
  minimum: Any = None
  exclusive_minimum: Any = None
  maximum: Any = None
  exclusive_maximum: Any = None
  choices: list[str] | None = None

  @classmethod
  def of(cls, entry: SettingEntry) -> 'SettingEntryOut':
    definition = entry.definition
    return cls(
      key=definition.key,
      group=definition.group.value,
      section=definition.section,
      label=definition.label,
      description=definition.description,
      type=entry.type,
      nullable=entry.nullable,
      value=entry.value,
      default=entry.default,
      source=entry.source.value,
      locked_by_env=entry.locked_by_env,
      requires_restart=definition.requires_restart,
      pending_restart=entry.pending_restart,
      choices=None if entry.choices is None else list(entry.choices),
      **entry.bounds,
    )


class SettingsOut(_Out):
  """Application settings and new-debate defaults, kept apart."""

  application: list[SettingEntryOut]
  debate_defaults: list[SettingEntryOut]

  @classmethod
  def of(cls, entries: Iterable[SettingEntry]) -> 'SettingsOut':
    out = [SettingEntryOut.of(e) for e in entries]
    return cls(
      application=[e for e in out if e.group == 'application'],
      debate_defaults=[e for e in out if e.group == 'debate_defaults'],
    )
