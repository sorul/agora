"""Structured conversational memory summaries (Phase 5 hybrid memory).

A `MemorySummary` condenses the party turns that left a debate's recent
window. It is memory, never evidence: every item keeps the ids of the
interventions it comes from, and its `category` says what the record
supports about it:

- `documented`: a referenced intervention has a claim the fact-checker
  found `supported`;
- `contradicted`: a referenced intervention has a `contradicted` claim;
- `opinion`: an argument or stance, not a factual statement;
- `unverified`: a factual statement nobody verified (the default for
  anything that cannot prove one of the stronger categories).

Only the summarizer's condensed lists (`positions`, `agreements`,
`disagreements`, `open_questions`) come from an LLM, and they are
validated against the stored rows before they are kept (see
`orchestration.summary`). Every other section (topic transitions,
evidence references, verification findings, unresolved contradictions,
corrections, moderator instructions, challenge state) is built from the
database rows, never by the LLM.

Versions are stored per debate in `memory_summaries` (migration 21):
every attempt gets the next `version`; a `rejected` one keeps no content
and its `reason`, and the latest `valid` one is what turns read.
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt

from agora.shared.types import NonEmptyStr, UtcDatetime, utc_now

SummaryCategory = Literal['documented', 'contradicted', 'opinion', 'unverified']
SUMMARY_CATEGORIES: tuple[SummaryCategory, ...] = (
  'documented',
  'contradicted',
  'opinion',
  'unverified',
)

ITEM_TEXT_MAX_CHARS = 400
Ids = Annotated[tuple[NonEmptyStr, ...], Field(min_length=1)]


class _Frozen(BaseModel):
  model_config = ConfigDict(frozen=True)


class SummaryItem(_Frozen):
  """One condensed point; `evidence_ids` are chunk ids cited by the
  referenced interventions (never new sources)."""

  text: Annotated[NonEmptyStr, Field(max_length=ITEM_TEXT_MAX_CHARS)]
  intervention_ids: Ids
  category: SummaryCategory
  evidence_ids: tuple[NonEmptyStr, ...] = ()


class PartyPosition(_Frozen):
  party_id: NonEmptyStr
  items: tuple[SummaryItem, ...] = ()


class OpenQuestion(_Frozen):
  """A question still open; `challenge_ids` link the pending challenges
  made by the referenced interventions (filled deterministically)."""

  text: Annotated[NonEmptyStr, Field(max_length=ITEM_TEXT_MAX_CHARS)]
  intervention_ids: Ids
  challenge_ids: tuple[int, ...] = ()


class TopicTransition(_Frozen):
  topic: NonEmptyStr
  intervention_id: NonEmptyStr


class SummaryEvidence(_Frozen):
  """A citation a summarized intervention made (validated at its turn)."""

  intervention_id: NonEmptyStr
  document_id: NonEmptyStr
  chunk_id: NonEmptyStr
  filename: NonEmptyStr


class VerificationFinding(_Frozen):
  claim_ref: NonEmptyStr
  intervention_id: NonEmptyStr
  speaker_id: NonEmptyStr
  status: NonEmptyStr


class UnresolvedContradiction(_Frozen):
  """A contradicted claim not yet `corrected` (`open` or
  `acknowledged`)."""

  claim_ref: NonEmptyStr
  intervention_id: NonEmptyStr
  speaker_id: NonEmptyStr
  resolution: NonEmptyStr


class CorrectionRef(_Frozen):
  """`intervention_id` corrected or acknowledged the claim `claim_ref`."""

  claim_ref: NonEmptyStr
  intervention_id: NonEmptyStr
  kind: NonEmptyStr


class ModeratorInstruction(_Frozen):
  intervention_id: NonEmptyStr
  text: NonEmptyStr


class ChallengeState(_Frozen):
  challenge_id: int
  kind: NonEmptyStr
  status: NonEmptyStr
  source_intervention_id: NonEmptyStr
  source_agent_id: NonEmptyStr
  target_agent_id: NonEmptyStr


class MemorySummary(_Frozen):
  """See the module doc for which sections come from where."""

  current_topic: NonEmptyStr
  topic_transitions: tuple[TopicTransition, ...] = ()
  positions: tuple[PartyPosition, ...] = ()
  agreements: tuple[SummaryItem, ...] = ()
  disagreements: tuple[SummaryItem, ...] = ()
  open_questions: tuple[OpenQuestion, ...] = ()
  evidence_refs: tuple[SummaryEvidence, ...] = ()
  verification_findings: tuple[VerificationFinding, ...] = ()
  unresolved_contradictions: tuple[UnresolvedContradiction, ...] = ()
  corrections: tuple[CorrectionRef, ...] = ()
  moderator_instructions: tuple[ModeratorInstruction, ...] = ()
  challenges: tuple[ChallengeState, ...] = ()

  @property
  def item_count(self) -> int:
    """Condensed (LLM) items kept."""
    return (
      sum(len(p.items) for p in self.positions)
      + len(self.agreements)
      + len(self.disagreements)
      + len(self.open_questions)
    )


class SummaryStatus(StrEnum):
  VALID = 'valid'
  REJECTED = 'rejected'


class MemorySummaryRecord(_Frozen):
  """One stored summary attempt. `covers_through_sequence` is the
  sequence of the last party turn it summarizes (attempted, when
  rejected); `chars` the size of its rendered prompt section."""

  debate_id: NonEmptyStr
  version: Annotated[int, Field(ge=1)]
  covers_through_intervention_id: str | None = None
  covers_through_sequence: NonNegativeInt = 0
  content: MemorySummary | None = None
  chars: NonNegativeInt = 0
  status: SummaryStatus = SummaryStatus.VALID
  reason: str | None = None
  model: str | None = None
  llm_call_id: str | None = None
  created_at: UtcDatetime = Field(default_factory=utc_now)
