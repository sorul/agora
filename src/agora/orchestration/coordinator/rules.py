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
  """The oldest addressed participant replies, skipping consecutive turns."""

  name = 'pending_reply'

  def decide(self, state: CoordinatorState) -> Decision | None:
    for pending in state.pending_replies:
      party_id = pending.party_id
      if state.is_eligible(party_id) and not state.would_repeat(party_id):
        return SpeakerSelected(party_id=party_id, reason='pending_reply')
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


class BalanceRule:
  """Fewest turns this round, then least recently spoken, then order."""

  name = 'balance'

  def decide(self, state: CoordinatorState) -> Decision | None:
    candidates = [p for p in state.eligible() if not state.would_repeat(p)]
    if not candidates:
      return None
    order = {party_id: i for i, party_id in enumerate(state.party_ids)}
    chosen = min(
      candidates,
      key=lambda p: (
        state.count(p),
        state.last_spoken_turn.get(p, -1),
        order[p],
      ),
    )
    return SpeakerSelected(party_id=chosen, reason='balance')
