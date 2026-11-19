"""Scheduling and lifecycle rules of directed moderator questions.

See `agora.debate.questions` for the states. This module holds the rules
that need the coordinator's limits and the event sink:

- `question_feasible`: whether the target can still get a turn (the
  accept-time check behind `question_unanswerable`), rebuilt from the
  persisted rounds and interventions like `graph._replay`.
- `directive_question`: the question that directs the next turn: the
  latest pending one whose target takes part (older ones surface once
  it is answered). At its target's cap it waits for the next round.
- `question_for_turn`: the question a party turn answers: the latest
  pending question of that speaker whose moderator row precedes the
  turn; it is the one presented in the turn's prompt and the only one
  the turn may resolve (captured by id when the prompt is built).
- `question.updated` (`question_payload`) is published after the commit
  of every change: creation (`pending`), answer, terminal outcome.
"""

from collections.abc import Collection, Sequence

from agora.debate.models import Debate, Intervention, Round, RoundStatus
from agora.debate.ports import DirectedQuestionRepository
from agora.debate.questions import DirectedQuestion, DirectedQuestionStatus
from agora.orchestration.coordinator.state import per_agent_cap
from agora.orchestration.events import EventSink


def question_feasible(
  debate: Debate,
  rounds: Sequence[Round],
  interventions: Sequence[Intervention],
  target: str,
) -> bool:
  """True while `target` may still get a turn under the current limits:
  no round started yet, a later round exists, or the current round is
  still open, not full and `target` is below its per-round cap."""
  if not rounds:
    return True
  config = debate.config
  current = max(rounds, key=lambda r: r.number)
  if current.number < config.rounds:
    return True
  if current.status is RoundStatus.COMPLETED:
    return False
  played = [
    i
    for i in interventions
    if i.is_party_turn
    and i.round_number == current.number
    and i.speaker_id in debate.party_ids
  ]
  if len(played) >= config.max_interventions_per_round:
    return False
  cap = per_agent_cap(config.max_interventions_per_round, len(debate.party_ids))
  return sum(1 for i in played if i.speaker_id == target) < cap


def directive_question(
  pending: Sequence[DirectedQuestion], party_ids: Collection[str]
) -> DirectedQuestion | None:
  """The latest pending question addressed to a participating party."""
  for question in sorted(pending, key=_order, reverse=True):
    if question.target_party in party_ids:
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


async def publish_settled(
  sink: EventSink,
  questions: DirectedQuestionRepository,
  before: Sequence[DirectedQuestion],
) -> None:
  """Announce those of the `before` (pending) questions that are no
  longer pending, after the write that settled them committed."""
  ids = [q.id for q in before if q.id is not None]
  for question in await questions.get_many(ids):
    if question.status is not DirectedQuestionStatus.PENDING:
      await publish_question(sink, question)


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
