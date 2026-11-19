"""Scheduling and lifecycle rules of directed moderator questions.

See `agora.debate.questions` for the states. This module holds the rules
that need the coordinator's limits and the event sink:

- `question_feasible`: whether one more question to the target fits in
  the turns left next to the pending ones (the accept-time check behind
  `question_unanswerable`, repeated in the write transaction), rebuilt
  from the persisted rounds and interventions like `graph._replay`.
- `directive_question`: the question that directs the next turn: the
  latest pending one whose target is below its cap in the round (older
  ones surface once it is answered); a question whose target is at its
  cap waits for the next round.
- `question_for_turn`: the question a party turn answers: the latest
  pending question of that speaker whose moderator row precedes the
  turn; it is the one presented in the turn's prompt and the only one
  the turn may resolve (captured by id when the prompt is built).
- `question.updated` (`question_payload`) is published after the commit
  of every change: creation (`pending`), answer, terminal outcome (the
  questions `DebateRepository.update_status` settled and returned).
"""

from collections.abc import Collection, Sequence

from agora.debate.models import Debate, Intervention, Round, RoundStatus
from agora.debate.ports import DirectedQuestionRepository
from agora.debate.questions import DirectedQuestion
from agora.orchestration.coordinator.state import per_agent_cap
from agora.orchestration.events import EventSink


def question_feasible(
  debate: Debate,
  rounds: Sequence[Round],
  interventions: Sequence[Intervention],
  target: str,
  pending: Sequence[DirectedQuestion],
  *,
  round_closed: bool = False,
) -> bool:
  """Whether one more question to `target` fits in the turns left,
  next to the `pending` questions competing for them.

  The capacity spans the current round (unless completed, or
  `round_closed`: the coordinator already decided to end it) and every
  later round: `total` turns (the round's free slots, then
  `max_interventions_per_round` per later round) and the target's own
  (its per-round cap minus its turns in the current round, bounded by
  the round's free slots, then the cap per later round). The question
  is accepted when the target's pending questions plus this one fit in
  its own turns and all pending questions plus this one in `total`.

  Each directed turn answers exactly one question, and the directive
  always serves a pending target still below its cap, so in the final
  round the bound is exact. Across rounds it is conservative: it
  guarantees capacity, not order (the scheduler may spend a round's
  turns on other targets and a later round may then leave the target
  at its cap with a question left, its turn going to a non-directed
  speaker); such a question ends `unanswerable` with the debate.
  """
  total, own = _remaining_turns(
    debate, rounds, interventions, target, round_closed=round_closed
  )
  to_target = sum(1 for q in pending if q.target_party == target)
  return to_target + 1 <= own and len(pending) + 1 <= total


def _remaining_turns(
  debate: Debate,
  rounds: Sequence[Round],
  interventions: Sequence[Intervention],
  target: str,
  *,
  round_closed: bool,
) -> tuple[int, int]:
  """The party turns still possible in the debate and those of
  `target`, rebuilt from the persisted rounds and interventions."""
  config = debate.config
  per_round = config.max_interventions_per_round
  cap = per_agent_cap(per_round, len(debate.party_ids))
  if not rounds:
    return config.rounds * per_round, config.rounds * cap
  current = max(rounds, key=lambda r: r.number)
  later = max(config.rounds - current.number, 0)
  total, own = later * per_round, later * cap
  if current.status is RoundStatus.COMPLETED or round_closed:
    return total, own
  played = [
    i
    for i in interventions
    if i.is_party_turn
    and i.round_number == current.number
    and i.speaker_id in debate.party_ids
  ]
  free = max(per_round - len(played), 0)
  mine = sum(1 for i in played if i.speaker_id == target)
  return total + free, own + min(max(cap - mine, 0), free)


def directive_question(
  pending: Sequence[DirectedQuestion], eligible: Collection[str]
) -> DirectedQuestion | None:
  """The latest pending question whose target is `eligible` (a party
  below its cap in the current round); `None` defers to the other
  rules."""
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
