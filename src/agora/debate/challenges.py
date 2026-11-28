"""Direct challenges between parties and their lifecycle.

Every valid `@ACRONYM` mention in a completed party turn becomes one
`Challenge` (see `orchestration.coordinator.mentions.classify_mentions`
for the deterministic intent), stored in the transaction of the turn
it comes from (`source_intervention_id`). `target_intervention_id` is
the target's most recent party turn before it, when it had spoken.

Kinds: `challenge` (the default: a rebuttal), `question`,
`clarification` (asks the target to clarify or specify) and
`reply_request` (the source asks for the floor to reply to the target;
the requester is the *source*).

The status moves forward only, once:

- `pending` → `answered`: by the turn that resolves it
  (`resolved_by_intervention_id`), in that turn's transaction. A
  challenge, question or clarification is answered by the target's next
  turn: the oldest pending source's entries, plus those of every source
  the turn mentions. A reply request is answered by the requester's
  next turn, whichever rule chose it.
- `pending` → `expired`: still pending when round `round_number +
  expiry_rounds` starts (`no_reply`).
- `pending` → `dropped`: the moderator changed the topic
  (`topic_changed`), in the topic change's transaction.
- `pending` → `expired`: the debate reached a terminal status, in the
  transaction of that status change (`TERMINAL_REASONS`:
  `debate_stopped`, `debate_finished` or `debate_failed`; resolved in
  the debate's last round). A terminal debate therefore never holds an
  actionable challenge; migration 30 closed the ones left pending by
  older versions (which only closed them on `finished`) the same way.

Pausing, resuming or restarting leaves pending challenges untouched:
the coordinator reads them from the table at every decision. Every
transition only moves `pending` rows, so re-running one (a retried
status write, a recovered debate) never changes an answered, expired or
dropped challenge: the history is kept.

One turn may answer several challenges at once: every pending entry of
the sources it answers (the oldest source plus the sources it mentions),
for example two challenges the same party raised in earlier turns. It
never answers a challenge of a source it neither owes first nor
mentions (see `agora.orchestration.challenges.resolution`).
"""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agora.debate.models import DebateStatus
from agora.shared.types import NonEmptyStr, UtcDatetime, utc_now

ChallengeKind = Literal[
  'challenge', 'question', 'clarification', 'reply_request'
]

EXPIRED_REASON = 'no_reply'
DROPPED_REASON = 'topic_changed'
# Reason of the challenges still pending when their debate reaches each
# terminal status (they become `expired`).
TERMINAL_REASONS: dict[DebateStatus, str] = {
  DebateStatus.STOPPED: 'debate_stopped',
  DebateStatus.FINISHED: 'debate_finished',
  DebateStatus.FAILED: 'debate_failed',
}


class ChallengeStatus(StrEnum):
  PENDING = 'pending'
  ANSWERED = 'answered'
  EXPIRED = 'expired'
  DROPPED = 'dropped'


class Challenge(BaseModel):
  """One challenge; `id` is `None` until it is stored."""

  model_config = ConfigDict(frozen=True)

  id: int | None = None
  debate_id: NonEmptyStr
  source_intervention_id: NonEmptyStr
  source_agent_id: NonEmptyStr
  target_agent_id: NonEmptyStr
  target_intervention_id: str | None = None
  kind: ChallengeKind = 'challenge'
  status: ChallengeStatus = ChallengeStatus.PENDING
  round_number: int = Field(ge=1)
  resolved_by_intervention_id: str | None = None
  resolved_round: int | None = None
  reason: str | None = None
  created_at: UtcDatetime = Field(default_factory=utc_now)
  resolved_at: UtcDatetime | None = None

  @property
  def is_reply_request(self) -> bool:
    return self.kind == 'reply_request'
