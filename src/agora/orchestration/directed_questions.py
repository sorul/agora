"""Scheduling and lifecycle rules of directed moderator questions.

See `agora.debate.questions` for the states. This module holds the rules
that need the coordinator and the event sink:

- `directive_question`: the question that directs the next turn: the
  latest pending one whose target is eligible (older ones surface once
  it is answered). A debate has no turn or round limit, so every
  question can still be answered while the debate runs.
- `question_for_turn`: the question a party turn answers: the latest
  pending question of that speaker whose moderator row precedes the
  turn; it is the one presented in the turn's prompt and the only one
  the turn may resolve (captured by id when the prompt is built).
- `question.updated` (`question_payload`) is published after the commit
  of every change: creation (`pending`), answer, terminal outcome (the
  questions `DebateRepository.update_status` settled and returned).
"""

from collections.abc import Collection, Sequence

from agora.debate.models import Intervention
from agora.debate.ports import DirectedQuestionRepository
from agora.debate.questions import DirectedQuestion
from agora.orchestration.events import EventSink


def directive_question(
  pending: Sequence[DirectedQuestion], eligible: Collection[str]
) -> DirectedQuestion | None:
  """The latest pending question whose target is `eligible`; `None`
  defers to the other rules."""
  for question in sorted(pending, key=_order, reverse=True):
    if question.target_party in eligible:
      return question
  return None


def question_for_turn(
  pending: Sequence[DirectedQuestion],
  transcript: Sequence[Intervention],
  speaker_id: str,
) -> tuple[DirectedQuestion, Intervention] | None:
  """The question the speaker's turn answers and its moderator row:
  the latest pending one addressed to the speaker among the rows of
  `transcript` (the rows before the turn)."""
  rows = {i.id: i for i in transcript}
  for question in sorted(pending, key=_order, reverse=True):
    row = rows.get(question.moderator_intervention_id)
    if row is not None and question.target_party == speaker_id:
      return question, row
  return None


def question_payload(question: DirectedQuestion) -> dict[str, object]:
  """The `question.updated` payload and the REST / snapshot entry."""
  data = question.model_dump(mode='json', exclude={'debate_id'})
  return {
    'id': data['id'],
    'moderator_intervention_id': data['moderator_intervention_id'],
    'target_party': data['target_party'],
    'status': data['status'],
    'response_intervention_id': data['response_intervention_id'],
    'reason': data['reason'],
    'created_at': data['created_at'],
    'resolved_at': data['resolved_at'],
  }


async def publish_question(sink: EventSink, question: DirectedQuestion) -> None:
  await sink.publish(
    'question.updated', question.debate_id, question_payload(question)
  )


async def settle_terminal_questions(
  questions: DirectedQuestionRepository, sink: EventSink
) -> list[DirectedQuestion]:
  """Startup sweep: settle the pending questions of terminal debates
  (a status written before migration 17, or by an older process) and
  announce them. Idempotent."""
  settled = await questions.settle_terminal()
  for question in settled:
    await publish_question(sink, question)
  return settled


def _order(question: DirectedQuestion) -> int:
  return question.id or 0
