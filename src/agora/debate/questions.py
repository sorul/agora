"""Directed moderator questions and their terminal lifecycle.

Every accepted moderator message addressed to one participating party
(`kind` `moderator`, one `addressed_to`, any `message_kind`) gets one
`DirectedQuestion`, stored in the transaction of its moderator row. Its
status moves forward only, once:

- `pending` → `answered`: the party turn whose prompt presented it
  (`response_intervention_id`), in the turn's own transaction. One turn
  answers at most one question.
- `pending` → `cancelled`: the debate became `stopped`
  (`debate_stopped`) or `failed` (`debate_failed`).
- `pending` → `unanswerable`: the debate became `finished` with the
  question still unanswered (`no_turns_left`).

The terminal outcomes are written with the terminal debate status (see
`TERMINAL_OUTCOMES`); pausing, resuming or restarting leaves pending
questions untouched. A question the target could no longer answer is
refused when asked (`QUESTION_UNANSWERABLE`), so nothing pending is ever
silently left behind.
"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from agora.debate.models import DebateStatus
from agora.shared.types import NonEmptyStr, UtcDatetime


class DirectedQuestionStatus(StrEnum):
  PENDING = 'pending'
  ANSWERED = 'answered'
  CANCELLED = 'cancelled'
  UNANSWERABLE = 'unanswerable'


QUESTION_UNANSWERABLE = 'question_unanswerable'
QUESTION_UNANSWERABLE_MESSAGE = (
  'La pregunta no se puede programar: con los límites actuales del debate'
  ' (rondas e intervenciones por ronda) el partido destinatario ya no'
  ' tiene ningún turno posible.'
)

# The outcome of a question still pending when the debate reaches each
# terminal status: `(status, reason)`.
TERMINAL_OUTCOMES: dict[DebateStatus, tuple[DirectedQuestionStatus, str]] = {
  DebateStatus.STOPPED: (DirectedQuestionStatus.CANCELLED, 'debate_stopped'),
  DebateStatus.FAILED: (DirectedQuestionStatus.CANCELLED, 'debate_failed'),
  DebateStatus.FINISHED: (
    DirectedQuestionStatus.UNANSWERABLE,
    'no_turns_left',
  ),
}


class DirectedQuestion(BaseModel):
  """One directed question; `id` is `None` until it is stored."""

  model_config = ConfigDict(frozen=True)

  id: int | None = None
  debate_id: NonEmptyStr
  moderator_intervention_id: NonEmptyStr
  target_party: NonEmptyStr
  status: DirectedQuestionStatus = DirectedQuestionStatus.PENDING
  response_intervention_id: str | None = None
  reason: str | None = None
  created_at: UtcDatetime
  resolved_at: UtcDatetime | None = None
