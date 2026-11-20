"""Ordered selection rules. Each returns a decision or defers with `None`.

All rules honour the per-agent cap (ineligible participants are never
chosen) and avoid consecutive turns whenever an alternative exists, except
an explicit moderator directive.
"""

from typing import Protocol

from agora.orchestration.coordinator.state import (
  CoordinatorState,
  Decision,
  SpeakerSelected,
)


class Rule(Protocol):
  name: str

  def decide(self, state: CoordinatorState) -> Decision | None: ...


class ModeratorPriorityRule:
  """The moderator's target speaks next, if still under the cap."""

  name = 'moderator_priority'

  def decide(self, state: CoordinatorState) -> Decision | None:
    target = state.moderator_directive
    if target is None or target not in state.party_ids:
      return None
    if not state.is_eligible(target):
      return None
    return SpeakerSelected(party_id=target, reason='moderator_priority')


class PendingReplyRule:
  """The oldest addressed participant replies, skipping consecutive turns.

  With challenge tracking, the oldest pending challenge, question or
  clarification whose target may answer (eligible, not a consecutive
  turn, and not an exchange between a pair that already reached
  `max_pair_exchanges` consecutive answers, which defers to the later
  rules); the reason stays `pending_reply` for compatibility. Without
  it, the round's pending replies (Phase 1).
  """

  name = 'pending_reply'

  def decide(self, state: CoordinatorState) -> Decision | None:
    if state.challenge_tracking:
      for challenge in state.owed_challenges():
        if not state.would_repeat(challenge.target):
          return SpeakerSelected(
            party_id=challenge.target, reason='pending_reply'
          )
      return None
    for pending in state.pending_replies:
      party_id = pending.party_id
      if state.is_eligible(party_id) and not state.would_repeat(party_id):
        return SpeakerSelected(party_id=party_id, reason='pending_reply')
    return None


class ReplyRequestRule:
  """The oldest honorable reply request gives its requester the floor.

  At most once per round per requester, and only when the requester was
  targeted by a challenge or has fewer turns than the average this round
  (see `CoordinatorState.honorable_reply_requests`): repeating a request
  never grants an extra turn.
  """

  name = 'reply_request'

  def decide(self, state: CoordinatorState) -> Decision | None:
    if not state.challenge_tracking:
      return None
    for request in state.honorable_reply_requests():
      if not state.would_repeat(request.source):
        return SpeakerSelected(party_id=request.source, reason='reply_request')
    return None


class OpeningRule:
  """Round 1: everyone opens once, in the configured order."""

  name = 'opening'

  def decide(self, state: CoordinatorState) -> Decision | None:
    if state.round_number != 1:
      return None
    for party_id in state.party_ids:
      if state.count(party_id) > 0 or not state.is_eligible(party_id):
        continue
      if state.would_repeat(party_id):
        continue
      return SpeakerSelected(party_id=party_id, reason='opening')
    return None


def balance_order(state: CoordinatorState) -> tuple[str, ...]:
  """Eligible participants that would not take a consecutive turn,
  ordered by the balance criteria: fewest turns this round, then not
  flagged for repetition in their last turn, then least recently spoken,
  then the configured order."""
  order = {party_id: i for i, party_id in enumerate(state.party_ids)}
  candidates = [p for p in state.eligible() if not state.would_repeat(p)]
  return tuple(
    sorted(
      candidates,
      key=lambda p: (
        state.count(p),
        p in state.repetition_flagged,
        state.last_spoken_turn.get(p, -1),
        order[p],
      ),
    )
  )


class BalanceRule:
  """Fewest turns this round, then unflagged, then least recently
  spoken, then order (see `balance_order`)."""

  name = 'balance'

  def decide(self, state: CoordinatorState) -> Decision | None:
    candidates = balance_order(state)
    if not candidates:
      return None
    return SpeakerSelected(party_id=candidates[0], reason='balance')
