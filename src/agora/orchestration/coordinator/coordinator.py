"""Deterministic turn coordinator: pure functions, no LLM and no I/O."""

from collections.abc import Sequence
from dataclasses import dataclass

from agora.orchestration.coordinator.mentions import parse_mentions
from agora.orchestration.coordinator.rules import (
  BalanceRule,
  ModeratorPriorityRule,
  OpeningRule,
  PendingReplyRule,
  ReplyRequestRule,
  Rule,
)
from agora.orchestration.coordinator.state import (
  CoordinatorState,
  Decision,
  EndReason,
  EndRound,
  PendingReply,
  TurnRecord,
)


def default_rules() -> list[Rule]:
  """The deterministic rule chain, in priority order: the moderator
  always wins, then pending challenges (`pending_reply`), then reply
  requests, the round-1 openings and balance.

  The hybrid LLM fallback (Phase 5) is not a rule of this chain: a rule
  that only runs when every other rule deferred would run exactly when
  nobody may speak. It hooks on the balance rule's outcome instead (see
  `coordinator.ambiguity`): the coordinator stays pure and reports a
  real tie, and the graph decides whether to ask the LLM.
  """
  return [
    ModeratorPriorityRule(),
    PendingReplyRule(),
    ReplyRequestRule(),
    OpeningRule(),
    BalanceRule(),
  ]


@dataclass(frozen=True)
class Explanation:
  """A decision with how it was reached: `rule` is the name of the rule
  that chose the speaker (`None` when a guard ended the round before the
  rules ran), `deferred` the rules that ran before it and deferred (all
  of them for `no_rule_matched`) and `eligible` the participants under
  their per-round cap."""

  decision: Decision
  rule: str | None
  deferred: tuple[str, ...]
  eligible: tuple[str, ...]


def decide(
  state: CoordinatorState, rules: Sequence[Rule] | None = None
) -> Decision:
  """Pick the next speaker or end the round (see `explain`)."""
  return explain(state, rules).decision


def explain(
  state: CoordinatorState, rules: Sequence[Rule] | None = None
) -> Explanation:
  """Pick the next speaker or end the round.

  The round ends when it reached `max_interventions_per_round`, when every
  participant has spoken and no reply is pending (or directed), or when
  nobody is eligible. With challenge tracking, a reply is pending while a
  challenge can still be answered or a reply request honored. Every
  chosen turn adds one intervention, so a round always ends within
  `max_interventions_per_round` decisions.
  """
  eligible = state.eligible()

  def ended(reason: EndReason, deferred: tuple[str, ...] = ()) -> Explanation:
    return Explanation(EndRound(reason=reason), None, deferred, eligible)

  if len(state.interventions) >= state.max_interventions_per_round:
    return ended('max_interventions')
  if not eligible:
    return ended('no_eligible_speaker')
  everyone_spoke = all(state.count(p) > 0 for p in state.party_ids)
  if state.challenge_tracking:
    owes_reply = bool(
      state.owed_challenges() or state.honorable_reply_requests()
    )
  else:
    owes_reply = any(p.party_id in eligible for p in state.pending_replies)
  directed = state.moderator_directive in eligible
  if everyone_spoke and not owes_reply and not directed:
    return ended('all_spoke')
  deferred: list[str] = []
  for rule in default_rules() if rules is None else rules:
    decision = rule.decide(state)
    if decision is not None:
      return Explanation(decision, rule.name, tuple(deferred), eligible)
    deferred.append(rule.name)
  return ended('no_rule_matched', tuple(deferred))


def apply_intervention(
  state: CoordinatorState, speaker_id: str, content: str
) -> CoordinatorState:
  """Return the state after `speaker_id` completed `content`.

  Mentions in `content` become pending replies (oldest first, no
  duplicates); the speaker's own pending reply and a moderator directive
  aimed at the speaker are cleared.
  """
  addressed = parse_mentions(content, state.participants, speaker_id)
  return record_turn(state, speaker_id, addressed)


def record_turn(
  state: CoordinatorState,
  speaker_id: str,
  addressed_to: Sequence[str],
  *,
  exchange_with: str | None = None,
  used_reply_request: bool = False,
) -> CoordinatorState:
  """Like `apply_intervention`, with addressees already resolved.

  `exchange_with`: the source of the challenge this turn answered, if
  any; consecutive answers between the same pair are counted (see
  `CoordinatorState.pair_capped`), any other turn resets the count.
  `used_reply_request`: the turn consumed a reply request of the
  speaker, which then grants nothing more this round.
  """
  if speaker_id not in state.party_ids:
    raise ValueError(f'unknown speaker: {speaker_id}')
  pending = [p for p in state.pending_replies if p.party_id != speaker_id]
  waiting = {p.party_id for p in pending}
  for party_id in addressed_to:
    known = party_id in state.party_ids and party_id != speaker_id
    if known and party_id not in waiting:
      pending.append(PendingReply(party_id=party_id, requested_by=speaker_id))
      waiting.add(party_id)
  pair: tuple[str, ...] = ()
  exchanges = 0
  if exchange_with is not None and exchange_with != speaker_id:
    pair = tuple(sorted((speaker_id, exchange_with)))
    exchanges = state.exchange_count + 1 if pair == state.exchange_pair else 1
  used = state.reply_requests_used
  if used_reply_request and speaker_id not in used:
    used = (*used, speaker_id)
  turn = state.turn_counter + 1
  directive = state.moderator_directive
  return state.model_copy(
    update={
      'interventions': (
        *state.interventions,
        TurnRecord(speaker=speaker_id, addressed_to=tuple(addressed_to)),
      ),
      'pending_replies': tuple(pending),
      'last_speaker': speaker_id,
      'turn_counter': turn,
      'last_spoken_turn': {**state.last_spoken_turn, speaker_id: turn},
      'moderator_directive': None if directive == speaker_id else directive,
      'exchange_pair': pair,
      'exchange_count': exchanges,
      'reply_requests_used': used,
      # Its new turn has not been checked yet (see `apply_repetition`).
      'repetition_flagged': tuple(
        p for p in state.repetition_flagged if p != speaker_id
      ),
    }
  )


def apply_repetition(
  state: CoordinatorState,
  speaker_id: str,
  *,
  flagged: bool,
  circular_with: Sequence[str] = (),
) -> CoordinatorState:
  """Record the repetition check of `speaker_id`'s last turn: a flagged
  party is deprioritized in balance tie-breaks until its next turn, and
  each circular exchange ends the pair's challenge-driven priority for
  the rest of the round."""
  marked = tuple(p for p in state.repetition_flagged if p != speaker_id)
  if flagged:
    marked = (*marked, speaker_id)
  pairs = list(state.circular_pairs)
  for other in circular_with:
    a, b = sorted((speaker_id, other))
    if other != speaker_id and (a, b) not in pairs:
      pairs.append((a, b))
  return state.model_copy(
    update={'repetition_flagged': marked, 'circular_pairs': tuple(pairs)}
  )


def start_round(state: CoordinatorState, round_number: int) -> CoordinatorState:
  """Reset per-round data (the hybrid LLM call count and the circular
  pairs included); debate-wide history, last speaker, pending
  challenges, the exchange count and repetition flags remain."""
  return CoordinatorState.model_validate(
    {
      **state.model_dump(),
      'round_number': round_number,
      'interventions': (),
      'pending_replies': (),
      'reply_requests_used': (),
      'llm_calls': 0,
      'circular_pairs': (),
    }
  )
